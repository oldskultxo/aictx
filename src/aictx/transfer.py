"""Task-scoped checkpoints. Never consult the repository-wide last session."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import subprocess
import sys
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path

TASK_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}")
PRIVATE = re.compile(r"(?i)(api[_-]?key|token|secret|password)\s*[:=]\s*[^\s,;]+")
FIELDS = {"summary": 420, "next_action": 240, "failure": 240, "decision": 240}


def clean(value, size=120, required=False):
    if (
        not isinstance(value, str)
        or len(value) > size
        or (required and not value.strip())
    ):
        raise ValueError(
            f"Expected {'nonempty ' if required else ''}text up to {size} characters"
        )
    return PRIVATE.sub(r"\1=<redacted>", value.strip())


def identifier(value):
    if not isinstance(value, str) or not TASK_ID.fullmatch(value):
        raise ValueError(
            "Use a task ID of 1–80 letters, digits, dots, underscores or hyphens"
        )
    return value


@contextmanager
def database(repo):
    base = repo / ".aictx"
    path = base / "transfers.sqlite3"
    if base.is_symlink() or not (base / "state.json").is_file() or path.is_symlink():
        raise ValueError("Run aictx init in a trusted working directory first")
    with closing(sqlite3.connect(path, timeout=5)) as db, db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS transfers (id TEXT PRIMARY KEY, rev INTEGER, data TEXT)"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS history (id TEXT, rev INTEGER, data TEXT, PRIMARY KEY(id,rev))"
        )
        yield db


def git(repo, *args):
    try:
        p = subprocess.run(
            [
                "git",
                "--no-optional-locks",
                "--literal-pathspecs",
                "-C",
                str(repo),
                *args,
            ],
            capture_output=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return p.stdout.decode(errors="replace").rstrip("\n") if p.returncode == 0 else None


def fingerprint(repo, name):
    path = repo / name
    if Path(name).is_absolute() or ".." in Path(name).parts:
        raise ValueError("Expected repository-relative files")
    if (
        not Path(name).parts
        or Path(name).parts[0] in {".git", ".aictx"}
        or path.resolve() != path
    ):
        raise ValueError("Expected ordinary project files without symlinks")
    if not path.exists():
        return "missing"
    if not path.is_file():
        raise ValueError("Evidence paths must be regular files")
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def snapshot(repo, paths):
    return {
        "branch": git(repo, "symbolic-ref", "--short", "-q", "HEAD"),
        "head": git(repo, "rev-parse", "--verify", "HEAD"),
        "worktree": str(repo),
        "files": {p: fingerprint(repo, p) for p in paths},
    }


def load(db, key):
    row = db.execute("SELECT data FROM transfers WHERE id=?", (key,)).fetchone()
    if not row:
        raise ValueError("Unknown task ID. Start it explicitly.")
    return json.loads(row[0])


def require_revision(task, revision):
    if type(revision) is not int or task["revision"] != revision:
        raise ValueError("Revision conflict. Resume this task before writing.")


def save(db, task, agent):
    rev = task["revision"]
    task.update(
        revision=rev + 1,
        agent=clean(agent, 64, True),
        updated=datetime.now(UTC).isoformat(timespec="seconds"),
    )
    key = task["id"]
    data = json.dumps(task)
    if rev:
        result = db.execute(
            "UPDATE transfers SET rev=?,data=? WHERE id=? AND rev=?",
            (rev + 1, data, key, rev),
        )
    else:
        result = db.execute(
            "INSERT OR IGNORE INTO transfers VALUES(?,?,?)", (key, 1, data)
        )
    if not result.rowcount:
        raise ValueError("Concurrent change or duplicate ID. Resume this task.")
    db.execute("INSERT INTO history VALUES(?,?,?)", (key, rev + 1, data))
    db.execute("DELETE FROM history WHERE id=? AND rev<=?", (key, rev + 1 - 20))
    return {k: task[k] for k in ("id", "revision", "status")}


def brief(repo, task, full=False):
    previous = task["snapshot"]
    current = snapshot(repo, previous["files"])
    changed = [
        p for p, digest in current["files"].items() if previous["files"][p] != digest
    ]
    drift = [k for k in ("worktree", "branch", "head") if previous[k] != current[k]]
    result = {
        k: task[k]
        for k in ("id", "revision", "status", "goal", "agent", "updated", "depends_on")
    }
    result["schema"] = "transfer/1"
    result["observed"] = {"branch": current["branch"], "head": current["head"]}
    # A Git change is a discovery hint, never evidence of task ownership.
    dirty = (
        git(
            repo,
            "status",
            "--porcelain=v1",
            "--untracked-files=no",
            "--",
            *current["files"],
        )
        if current["files"]
        else None
    )
    if dirty:
        result["observed"]["tracked_changes"] = dirty.splitlines()[:4]
    if changed or drift:
        result["inferred"] = {
            "review_required": drift,
            "changed_files": changed,
            "action": "Inspect changes before accepting prior guidance",
        }
    else:
        result["reported"] = task["reported"]
        if task["sources"]:
            result["sources"] = task["sources"]
        result["files"] = list(current["files"])
        if task.get("check"):
            check = task["check"]
            result["observed"]["check"] = check
            if check["exit_code"] == 0 and check["stable"]:
                result["verified"] = {"process_exited_zero": check["label"]}
    if full:
        result["checkpoint"] = task
    if not full:
        # Keep whole fields or omit them. Never truncate a command, claim or path.
        for group, key in (
            (result["observed"], "tracked_changes"),
            (result, "files"),
            (result.get("inferred", {}), "changed_files"),
            (result, "sources"),
            (result, "reported"),
            (result, "depends_on"),
            (result["observed"], "branch"),
        ):
            if len(json.dumps(result, ensure_ascii=False).encode()) <= 2400:
                break
            if key in group:
                group.pop(key)
                result.setdefault("omitted", []).append(key)
    return result


def perform(
    repo,
    action,
    *,
    task_id="",
    agent_id="unknown",
    revision=None,
    goal="",
    files=None,
    depends_on=None,
    status="",
    full=False,
    offset=0,
    **fields,
):
    repo = repo.resolve()
    if type(full) is not bool:
        raise ValueError("full must be a boolean")
    with database(repo) as db:
        if action == "list":
            if type(offset) is not int or offset < 0:
                raise ValueError("Invalid offset")
            rows = db.execute(
                "SELECT data FROM transfers ORDER BY id LIMIT 10 OFFSET ?", (offset,)
            )
            return {
                "tasks": [
                    {k: t[k] for k in ("id", "status", "revision", "goal")}
                    for t in (json.loads(row[0]) for row in rows)
                ]
            }
        key = identifier(task_id)
        if action == "history":
            rows = db.execute(
                "SELECT rev,data FROM history WHERE id=? ORDER BY rev DESC", (key,)
            )
            if revision is None:
                return {
                    "revisions": [
                        {
                            k: entry[k]
                            for k in ("revision", "updated", "agent", "status")
                        }
                        for _, data in rows
                        for entry in [json.loads(data)]
                    ]
                }
            for rev, data in rows:
                if rev == revision:
                    return {"historical": json.loads(data)}
            raise ValueError("Revision not retained")
        if action == "start":
            if (depends_on is not None and not isinstance(depends_on, list)) or len(
                depends_on or []
            ) > 10:
                raise ValueError("Expected up to ten dependencies")
            for dep in depends_on or []:
                load(db, identifier(dep))
            task = {
                "id": key,
                "revision": 0,
                "status": "active",
                "goal": clean(goal, 240, True),
                "reported": {},
                "depends_on": depends_on or [],
            }
        else:
            task = load(db, key)
            if action == "resume":
                return brief(repo, task, full)
            require_revision(task, revision)
            if action not in {"checkpoint", "finish"}:
                raise ValueError("Unknown transfer action")
            if action == "finish":
                if status not in {"success", "failure"}:
                    raise ValueError("Finish requires success or failure")
                clean(fields.get("summary"), 420, True)
            elif status and status not in {"active", "blocked", "paused"}:
                raise ValueError("Invalid checkpoint status")
            task["status"] = status or "active"
        for k, value in fields.items():
            if k not in FIELDS:
                raise ValueError(f"Unknown field: {k}")
            if value is not None:
                task["reported"][k] = clean(value, FIELDS[k])
        if files is None:
            files = list(task.get("snapshot", {}).get("files", {}))
        if (
            not isinstance(files, list)
            or len(files) > 16
            or any(not isinstance(p, str) or not p or len(p) > 240 for p in files)
        ):
            raise ValueError("Expected up to 16 paths of at most 240 characters")
        snap = snapshot(repo, files)
        if task.get("snapshot") != snap:
            # Never reattach old claims or a check to a different source tree.
            task.pop("check", None)
            task["reported"] = {
                k: v for k, v in task["reported"].items() if fields.get(k) is not None
            }
        authors = task.setdefault("sources", {})
        for k in FIELDS:
            if k not in task["reported"]:
                authors.pop(k, None)
            elif fields.get(k) is not None:
                authors[k] = {
                    "revision": task["revision"] + 1,
                    "agent": clean(agent_id, 64, True),
                }
        task["snapshot"] = snap
        task.setdefault("origin", {k: snap[k] for k in ("worktree", "branch", "head")})
        return save(db, task, agent_id)


def run_check(repo, task_id, revision, agent, label, command):
    """CLI only. Never accept executable commands from a stored handoff or MCP."""
    key = identifier(task_id)
    label = clean(label, 100, True)
    agent = clean(agent, 64, True)
    if not command:
        raise ValueError("Pass a validation command after --")
    with database(repo) as db:
        task = load(db, key)
        require_revision(task, revision)
        before = snapshot(repo, task["snapshot"]["files"])
        if before != task["snapshot"] or not before["files"]:
            raise ValueError("Checkpoint current files before checking")
        task["check"] = {
            "label": label,
            "exit_code": None,
            "agent": agent,
            "started": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        task["status"] = "active"
        save(db, task, agent)
    # Durable pending marker survives a killed runner. Never lock while running.
    code = subprocess.run(command, cwd=repo, stdout=sys.stderr, check=False).returncode
    with database(repo) as db:
        task["check"]["exit_code"] = code
        task["check"]["ended"] = datetime.now(UTC).isoformat(timespec="seconds")
        current = before == snapshot(repo, before["files"])
        task["check"]["stable"] = current
        receipt = save(db, task, agent)
        receipt.update(exit_code=code, current=current)
        return receipt
