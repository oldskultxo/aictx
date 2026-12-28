"""Cooperative task ownership across linked local Git worktrees."""

import json
import re
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path

from .decisions_cli import load_cards, select
from .transfer import (
    FIELDS,
    clean,
    evidence_path,
    fingerprint,
    git,
    identifier,
    snapshot,
)

LEASE = 1800


def root_for(path):
    top = git(path, "rev-parse", "--show-toplevel")
    if not top:
        raise ValueError("Team mode requires a local Git worktree")
    return Path(top).resolve()


@contextmanager
def board(repo):
    if repo != root_for(repo):
        raise ValueError("Use the worktree root")
    common = git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if not common or not Path(common).is_absolute():
        raise ValueError("Cannot locate the common Git directory")
    base = Path(common) / "aictx-team"
    path = base / "board.sqlite3"
    if base.is_symlink() or path.is_symlink():
        raise ValueError("Team state may not be a symlink")
    base.mkdir(mode=0o700, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=4)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, data TEXT NOT NULL,state TEXT NOT NULL)"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS events(id TEXT,revision INTEGER,data TEXT,PRIMARY KEY(id,revision))"
        )
        db.execute(
            """CREATE TABLE IF NOT EXISTS edits(
            owner TEXT,path TEXT,digest TEXT,expires INTEGER,updated INTEGER,PRIMARY KEY(owner,path))"""
        )
        db.execute("CREATE INDEX IF NOT EXISTS active_edits ON edits(expires)")
        db.execute(
            "CREATE TABLE IF NOT EXISTS findings(id INTEGER PRIMARY KEY AUTOINCREMENT, data TEXT NOT NULL)"
        )
        columns = {r[1] for r in db.execute("PRAGMA table_info(edits)")}
        for column in ("worktree", "branch", "pending", "changes", "session_key"):
            if column not in columns:
                db.execute(
                    f"ALTER TABLE edits ADD COLUMN {column} "
                    + (
                        "INTEGER DEFAULT 0"
                        if column in ("pending", "changes")
                        else "TEXT"
                    )
                )
        db.execute(
            "CREATE INDEX IF NOT EXISTS edit_scope ON edits(worktree,branch,updated)"
        )
        yield db


def paths_for(repo, files):
    if not isinstance(files, list) or not 1 <= len(files) <= 16:
        raise ValueError("Declare 1 to 16 files")
    for name in files:
        if (
            not isinstance(name, str)
            or not name
            or len(name) > 240
            or Path(name).as_posix() != name
            or "\\" in name
            or any(ord(c) < 32 for c in name)
        ):
            raise ValueError("Use canonical relative file names")
        evidence_path(repo, name)
    return sorted(set(files))


def overlap(left, right):
    for a in left:
        for b in right:
            x, y = a.casefold(), b.casefold()
            if x == y or x.startswith(y + "/") or y.startswith(x + "/"):
                return a
    return None


def state(job, now):
    if job["state"] == "active" and job["until"] <= now:
        return "expired"
    return job["state"]


def summary(job, now):
    result = {
        k: job[k]
        for k in ("id", "revision", "goal", "files", "owner", "to", "until")
        if job.get(k)
    }
    result["state"] = state(job, now)
    snap = job.get("snapshot", {})
    result["worktree"] = job.get("worktree", snap.get("worktree"))
    result["branch"] = job.get("branch", snap.get("branch"))
    result["agent"] = job.get("owner", job.get("author"))
    result["updated"] = job.get("updated")
    return result


def write(db, job, actor, event, now):
    job["revision"] += 1
    job.update(actor=actor, event=event, updated=now)
    data = json.dumps(job)
    key = job["id"]
    db.execute(
        "INSERT INTO jobs VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET data=excluded.data,state=excluded.state",
        (key, data, job["state"]),
    )
    db.execute("INSERT INTO events VALUES(?,?,?)", (key, job["revision"], data))
    db.execute(
        "DELETE FROM events WHERE id=? AND revision<=?", (key, job["revision"] - 20)
    )
    return summary(job, now)


def drift(repo, job):
    saved = job.get("snapshot")
    if not saved:
        return []
    expected = {**saved["files"], **saved["dependencies"]}
    return sorted(p for p, d in expected.items() if fingerprint(repo, p) != d)


def branch_id(repo):
    ref = git(repo, "symbolic-ref", "-q", "HEAD") or git(
        repo, "rev-parse", "--verify", "HEAD"
    )
    if not ref:
        raise ValueError("Cannot determine current branch")
    return ref


def local_snapshot(repo, branch, saved):
    if saved.get("worktree") != str(repo):
        return False
    if branch.startswith("refs/heads/"):
        return saved.get("branch") == branch.removeprefix("refs/heads/")
    return saved.get("branch") == "(detached)" and saved.get("head") == branch


def reservations(db, jobs, files, repo, now, session=None, skip=None):
    """Physical collisions block. Other checkouts only signal integration risk."""
    warnings = []

    def inspect(owner, path, tree, branch, task=None):
        if not tree or tree == str(repo):
            return f"Scope reserved by {owner}" + (f" on {task}" if task else "")
        if len(warnings) < 10:
            warnings.append(dict(file=path, owner=owner, branch=branch, task=task))

    for job in jobs:
        if job["id"] == skip or job["state"] != "active":
            continue
        path = overlap(files, job["files"])
        if path:
            error = inspect(
                job["owner"], path, job.get("worktree"), job.get("branch"), job["id"]
            )
            if error:
                return error, []
    for owner, name, tree, branch in db.execute(
        "SELECT owner,path,worktree,branch FROM edits WHERE expires>?", (now,)
    ):
        path = overlap(files, [name])
        if path and owner != session:
            error = inspect(owner, path, tree, branch)
            if error:
                return error, []
    return None, warnings


def check_owner(repo, job, actor, now):
    if (
        state(job, now) != "active"
        or job.get("owner") != actor
        or job.get("worktree") != str(repo)
    ):
        raise ValueError("No current lease for this agent and worktree")
    if branch_id(repo) != job["branch"]:
        raise ValueError("Branch changed during the lease")


def view(repo, job, now):
    out = summary(job, now)
    changed = drift(repo, job)
    if changed:
        out["review_required"] = changed
    elif job.get("reported") and state(job, now) != "expired":
        out["reported"] = job["reported"]
    if job.get("snapshot"):
        snap = job["snapshot"]
        out["source"] = {
            "head": snap["head"],
            "branch": snap["branch"],
            "agent": job["author"],
        }
        if snap["gaps"]:
            out["scope_gaps"] = snap["gaps"]
    if job.get("edited"):
        out["unreviewed_edits"] = sorted(job["edited"])
    if state(job, now) == "expired" or job.get("recovered"):
        out["review_interruption"] = True
    cards = select(load_cards(repo), set(job["files"]))
    if cards:
        out["decisions"] = cards
    return out


def execute(repo, action, **opts):
    from .activity import notice, record

    try:
        result = _execute(repo, action, **opts)
    except ValueError as exc:
        if str(exc).startswith("Scope reserved"):
            record(repo, "reservation_conflicts")
        raise
    if action in {"add", "claim", "checkpoint", "handoff", "finish"} and "id" in result:
        record(repo, "team_" + action)
    if result.get("review_required"):
        record(repo, "team_drift_reads")
    if result.get("decisions"):
        record(repo, "decision_matches", len(result["decisions"]))
    if result.get("integration_warnings"):
        record(repo, "integration_warnings")
        notice(repo, result, "integration_warnings", essential=True)
    elif result.get("review_required") or result.get("review_interruption"):
        notice(repo, result, "review_required", essential=True)
    elif action in {"handoff", "checkpoint", "finish"} or (
        action == "claim" and result.get("reported")
    ):
        notice(repo, result, "team_" + action)
    elif action not in {"before", "after"}:
        notice(repo, result, "team_" + action, detail=True)
    return result


def _execute(
    repo,
    action,
    *,
    task_id=None,
    agent_id=None,
    revision=None,
    files=None,
    goal=None,
    to=None,
    reviewed=False,
    session=None,
    **fields,
):
    repo = Path(repo).resolve()
    if action not in {
        "add",
        "claim",
        "status",
        "history",
        "checkpoint",
        "handoff",
        "finish",
        "before",
        "after",
    }:
        raise ValueError("Unknown team action")
    if session is not None and (
        action != "claim"
        or not isinstance(session, str)
        or not re.fullmatch(r"(codex|claude|copilot)-[a-f0-9]{16}", session)
    ):
        raise ValueError("Invalid claim session")
    if action in ("add", "status") and revision is not None:
        raise ValueError("Unexpected revision")
    if type(reviewed) is not bool or reviewed and action != "claim":
        raise ValueError("Only a claim can acknowledge review")
    if revision is not None and (type(revision) is not int or revision < 1):
        raise ValueError("Expected a positive revision")
    if to is not None:
        if action not in {"add", "handoff"}:
            raise ValueError("Unexpected recipient")
        to = identifier(to)
    if (
        files is not None
        and action not in {"add", "before", "after"}
        or goal is not None
        and action != "add"
    ):
        raise ValueError("Only declare scope and goal when adding work")
    notes = {}
    for k, v in fields.items():
        if k not in FIELDS or action not in {"add", "checkpoint", "handoff", "finish"}:
            raise ValueError("Unexpected team field")
        notes[k] = clean(v, FIELDS[k], True)
    actor = identifier(agent_id) if action not in {"status", "history"} else None
    key = identifier(task_id) if task_id is not None else None
    with board(repo) as db:
        now = int(time.time())
        # A hook or checkpoint reads only its own task, even on a large board.
        if action == "claim" or (action == "status" and key is None):
            rows = db.execute(
                "SELECT id,data FROM jobs WHERE state!='done' ORDER BY rowid"
            )
        else:
            rows = db.execute("SELECT id,data FROM jobs WHERE id=?", (key,))
        jobs = {k: json.loads(data) for k, data in rows}
        if action == "status" and key is None:
            return {
                "reservations": [
                    {"owner": o, "file": p, "expires": e, "worktree": w, "branch": b}
                    for o, p, e, w, b in db.execute(
                        "SELECT owner,path,expires,worktree,branch FROM edits WHERE expires>?",
                        (now,),
                    )
                ],
                "tasks": [
                    summary(j, now) for j in jobs.values() if j["state"] != "done"
                ],
            }
        if action == "add":
            if not key or key in jobs:
                raise ValueError("Provide a new unique task ID")
            job = {
                "id": key,
                "revision": 0,
                "state": "queued",
                "goal": clean(goal, 240, True),
                "files": paths_for(repo, files),
                "to": to,
                "reported": notes,
            }
            job.update(snapshot=snapshot(repo, job["files"]), author=actor)
            return write(db, job, actor, action, now)

        if action == "claim":
            if session and any(
                j.get("session") == session
                and j["state"] == "active"
                and j["id"] != key
                for j in jobs.values()
            ):
                raise ValueError("Session already assigned")
            if key is None and (reviewed or revision is not None):
                raise ValueError("Review requires a specific task")
            if key and key not in jobs:
                raise ValueError("Unknown task")
            branch = branch_id(repo)
            for job in jobs.values():
                if key and job["id"] != key:
                    continue
                current = state(job, now)
                if current not in {"queued", "expired"} or job.get("to") not in {
                    None,
                    actor,
                }:
                    if key:
                        raise ValueError(
                            "Task unavailable or addressed to another agent"
                        )
                    continue
                if (
                    not key
                    and job.get("snapshot")
                    and not local_snapshot(repo, branch, job["snapshot"])
                ):
                    continue
                if current == "expired" and not key:
                    continue
                error, warnings = reservations(
                    db, jobs.values(), job["files"], repo, now, session, job["id"]
                )
                if error:
                    if key:
                        raise ValueError(error)
                    continue
                changed = drift(repo, job)
                if revision is not None and revision != job["revision"]:
                    raise ValueError("Revision conflict")
                if current == "expired" or changed or job.get("edited"):
                    if not key:
                        continue
                    if not reviewed or revision != job["revision"]:
                        raise ValueError(
                            "Review status and history, then claim with reviewed and current revision"
                        )
                    job.pop("snapshot", None)
                    job.pop("edited", None)
                    job["reported"] = {}
                    job["recovered"] = True
                paths_for(repo, job["files"])
                if session:
                    db.executemany(
                        "UPDATE edits SET expires=0 WHERE owner=? AND path=?",
                        [(session, p) for p in job["files"]],
                    )
                job.update(
                    session=session,
                    state="active",
                    owner=actor,
                    worktree=str(repo),
                    to=None,
                    until=now + LEASE,
                    branch=branch,
                )
                write(db, job, actor, action, now)
                result = view(repo, job, now)
                if warnings:
                    result["integration_warnings"] = warnings
                return result
            return {"available": False}

        if key not in jobs:
            raise ValueError("Unknown task")
        job = jobs[key]
        if action == "status":
            return view(repo, job, now)
        if action == "history":
            rows = [
                json.loads(r[0])
                for r in db.execute(
                    "SELECT data FROM events WHERE id=? ORDER BY revision DESC", (key,)
                )
            ]
            return {
                "historical": [
                    {
                        k: j[k]
                        for k in (
                            "revision",
                            "actor",
                            "updated",
                            "event",
                            "to",
                            "reported",
                            "edited",
                        )
                        if j.get(k)
                    }
                    for j in rows
                    if revision is None or j["revision"] == revision
                ]
            }
        check_owner(repo, job, actor, now)
        if action in {"before", "after"}:
            names = paths_for(repo, files)
            if set(names) - set(job["files"]):
                raise ValueError("Edit outside reserved files")
            if action == "before":
                others = [
                    json.loads(r[0])
                    for r in db.execute(
                        "SELECT data FROM jobs WHERE state='active' AND id!=?", (key,)
                    )
                ]
                error, warnings = reservations(
                    db, others, names, repo, now, job.get("session")
                )
                if error:
                    raise ValueError(error)
                return {
                    "allowed": True,
                    **({"integration_warnings": warnings} if warnings else {}),
                }
            edited = job.setdefault("edited", {})
            values = {p: fingerprint(repo, p) for p in names}
            if all(edited.get(p) == v for p, v in values.items()):
                return summary(job, now)
            edited.update(values)
            job["until"] = now + LEASE
            return write(db, job, actor, action, now)
        if job["revision"] != revision:
            raise ValueError("Revision conflict. Read team status first.")
        if action in {"handoff", "finish"} and "summary" not in notes:
            raise ValueError("Supply the actual outcome in summary")
        if action == "handoff" and not to:
            raise ValueError("Choose a recipient")
        if action == "finish":
            job["state"] = "done"
        if action == "handoff":
            job.update(state="queued", to=to)
        if action == "checkpoint":
            job["until"] = now + LEASE
        else:
            for field in ("until", "owner", "worktree", "session"):
                job.pop(field, None)
        job.pop("edited", None)
        job.pop("recovered", None)
        if drift(repo, job):
            job["reported"] = {}
        if action == "finish":
            for k in ("next_action", "failure"):
                job["reported"].pop(k, None)
        job["snapshot"] = snapshot(repo, job["files"])
        job["author"] = actor
        job["reported"] = {**job.get("reported", {}), **notes}
        return write(db, job, actor, action, now)
