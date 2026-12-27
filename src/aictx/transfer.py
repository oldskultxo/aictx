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


def normalized_goal(goal):
    return " ".join(goal.casefold().split())


def matching_tasks(db, query):
    """Build a derived index lazily. IDs and goals are immutable across revisions.
    A trigger leaves new IDs discoverable even when an older client creates them.
    """
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='goals'"
    ).fetchone():
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS goals(id TEXT PRIMARY KEY, goal TEXT)")
        db.execute("CREATE INDEX IF NOT EXISTS by_goal ON goals(goal)")
        db.execute(
            "CREATE TRIGGER IF NOT EXISTS new_goal AFTER INSERT ON transfers BEGIN INSERT OR REPLACE INTO goals(id) VALUES(NEW.id); END"
        )
        db.execute("INSERT OR IGNORE INTO goals(id) SELECT id FROM transfers")
    pending = db.execute(
        "SELECT id,data FROM goals JOIN transfers USING(id) WHERE goal IS NULL"
    ).fetchall()
    if pending:
        db.executemany(
            "UPDATE goals SET goal=? WHERE id=?",
            ((normalized_goal(json.loads(data)["goal"]), key) for key, data in pending),
        )
    # A concurrent start between the two SELECTs may still have a NULL key.
    rows = db.execute(
        "SELECT data FROM goals JOIN transfers USING(id) WHERE goal=? OR goal IS NULL",
        (query,),
    )
    for (record,) in rows:
        task = json.loads(record)
        if normalized_goal(task["goal"]) == query:
            yield task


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


def evidence_path(repo, name):
    path = repo / name
    if Path(name).is_absolute() or ".." in Path(name).parts:
        raise ValueError("Expected repository-relative files")
    if (
        not Path(name).parts
        or Path(name).parts[0] in {".git", ".aictx"}
        or path.resolve() != path
    ):
        raise ValueError("Expected ordinary project files without symlinks")
    if path.exists() and not path.is_file():
        raise ValueError("Evidence paths must be regular files")
    return path


def fingerprint(repo, name):
    path = evidence_path(repo, name)
    if not path.exists():
        return "missing"
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def snapshot(repo, paths, *, exhaustive=False, recorded=None):
    files = {p: fingerprint(repo, p) for p in paths}
    if recorded is not None:
        scope = {p: fingerprint(repo, p) for p in recorded.get("dependencies", {})}
        gaps = list(recorded.get("gaps", []))
    elif files:
        from .scope import discover

        scope, gaps = discover(repo, files, fingerprint, exhaustive=exhaustive)
    else:
        scope, gaps = {}, []
    # One Git process, including for unborn branches. Never stage or refresh the index.
    status = git(
        repo,
        "status",
        "--porcelain=v2",
        "--branch",
        "--no-ahead-behind",
        "--untracked-files=no",
        "--",
        *(list(files) or [".aictx/state.json"]),
    )
    headers = {}
    dirty = []
    for line in (status or "").splitlines():
        if line.startswith("# branch."):
            key, _, value = line[9:].partition(" ")
            headers[key] = value
        elif line:
            dirty.append(line)
    if status is None and (repo / ".git").exists():
        gaps.append("git_unavailable")
    return {
        "branch": headers.get("head"),
        "head": headers.get("oid"),
        "worktree": str(repo),
        "files": files,
        "dependencies": {k: v for k, v in scope.items() if k not in files},
        "gaps": gaps,
        "dirty": dirty[:4],
    }


def same_checkout(saved, current):
    if any(saved[k] != current[k] for k in ("worktree", "branch")):
        return False
    return saved["branch"] != "(detached)" or saved["head"] == current["head"]


def compare(repo, previous, current):
    old = {**previous.get("dependencies", {}), **previous["files"]}
    new = {**current["dependencies"], **current["files"]}
    changed = sorted(k for k in old.keys() | new.keys() if old.get(k) != new.get(k))
    drift = [k for k in ("worktree", "branch") if previous[k] != current[k]]
    if "dependencies" not in previous:
        drift.append("upgrade_scope")
    if previous["files"].keys() != current["files"].keys():
        drift.append("scope")
    if previous["head"] != current["head"]:
        heads = (previous["head"], current["head"])
        if all(re.fullmatch(r"[a-f0-9]{40,64}", h or "") for h in heads) and new:
            diff = git(
                repo,
                "diff",
                "--no-ext-diff",
                "--no-textconv",
                "--name-only",
                *heads,
                "--",
                *sorted(new),
            )
            if diff != "":
                drift.append("head")
        else:
            drift.append("head")
    if current["gaps"] or previous.get("gaps"):
        drift.append("incomplete_scope")
    return changed, drift


def invalid(repo, previous, current):
    return any(compare(repo, previous, current))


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
    # A recorded pass warrants rediscovery, including newly created imports.
    checked = bool(task.get("check"))
    current = (
        snapshot(repo, previous["files"], exhaustive=True)
        if checked
        else snapshot(repo, previous["files"], recorded=previous)
    )
    changed, drift = compare(repo, previous, current)
    result = {
        k: task[k]
        for k in ("id", "revision", "status", "goal", "agent", "updated", "depends_on")
    }
    result["schema"] = "transfer/1"
    result["observed"] = {"branch": current["branch"], "head": current["head"]}
    if current["dirty"]:
        result["observed"]["tracked_changes"] = current["dirty"]
    if current["gaps"]:
        result["observed"]["scope_gaps"] = current["gaps"]
    if task.get("recovery"):
        drift.append("unreviewed_edits")
    if changed or drift:
        if (
            checked
            and task["check"].get("stable")
            and task["check"].get("exit_code") == 0
        ):
            from .activity import record

            record(repo, "stale_pass_reads")
        if (
            not changed
            and drift == ["incomplete_scope"]
            and task["reported"].get("failure")
        ):
            result["reported"] = {"failure": task["reported"]["failure"]}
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
    if task.get("recovery"):
        pending = task["recovery"]
        result["recovery"] = {
            "edited": list(pending["edits"])[:4],
            "review_required": True,
        }
        if pending.get("pending_check"):
            result["recovery"]["pending_check"] = pending["pending_check"]
        if pending.get("truncated") or len(pending["edits"]) > 4:
            result["recovery"]["more"] = True
    if task.get("check", {}).get("exit_code", 0) is None:
        result["recovery"] = {
            "pending_check": task["check"]["label"],
            "action": "Inspect side effects before retrying",
        }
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


def compact(result):
    """Keep provenance available via normal resume, never omit a review warning."""
    if "inferred" in result or "recovery" in result or "id" not in result:
        return result
    view = {
        k: result[k]
        for k in (
            "id",
            "revision",
            "status",
            "goal",
            "files",
            "reported",
            "omitted",
            "notice",
        )
        if k in result and result[k] != [] and result[k] != {}
    }
    if "check" in result["observed"]:
        check = result["observed"]["check"]
        view["observed"] = {
            "check": {
                k: check[k] for k in ("label", "exit_code", "stable") if k in check
            }
        }
    return view


def perform(repo, action, **opts):
    from .activity import notice, record

    result = _perform(repo, action, **opts)
    if action == "resume" and result.get("id"):
        event = (
            "transfer_review_reads"
            if result.get("inferred")
            or result.get("recovery")
            or result.get("reason") == "review_required"
            else "transfer_reads"
        )
        record(repo, event)
        notice(repo, result, event, essential=event == "transfer_review_reads")
    elif action in {"start", "checkpoint", "finish"}:
        record(repo, "transfer_" + action)
        notice(repo, result, "transfer_" + action, detail=action == "start")
    return result


def _perform(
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
        if action == "resume" and goal and task_id:
            raise ValueError("Provide either an ID or a goal")
        if action == "resume" and not task_id:
            query = normalized_goal(clean(goal, 240, True))
            matches = []
            current = snapshot(repo, [])
            for candidate in matching_tasks(db, query):
                if candidate["status"] == "success" or not same_checkout(
                    candidate["snapshot"], current
                ):
                    continue
                matches.append(candidate)
                if len(matches) == 2:
                    return {"continuity": False, "reason": "ambiguous"}
            if not matches:
                return {"continuity": False}
            result = brief(repo, matches[0], full)
            if "inferred" in result:
                return {
                    "continuity": False,
                    "reason": "review_required",
                    "id": result["id"],
                }
            return result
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
            if status and status not in {"active", "blocked", "paused"}:
                raise ValueError("Invalid initial status")
            task = {
                "id": key,
                "revision": 0,
                "status": status or "active",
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
            if task.get("check", {}).get("exit_code", 0) is None:
                if files is None:
                    raise ValueError(
                        "Inspect pending check and explicitly supply files"
                    )
                task.pop("check")
            if task.pop("recovery", None):
                if files is None:
                    raise ValueError(
                        "Review observed edits and explicitly supply files"
                    )
                task["reported"] = {}
            if task["status"] == "success":
                for field in ("failure", "next_action"):
                    task["reported"].pop(field, None)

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
        snap = snapshot(repo, files, exhaustive=bool(task.get("check")))
        if "snapshot" in task and not same_checkout(task["snapshot"], snap):
            raise ValueError(
                "Different worktree or branch. Resume in the original checkout."
            )
        if "snapshot" not in task or invalid(repo, task["snapshot"], snap):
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
    from .activity import notice, record

    result = _run_check(repo, task_id, revision, agent, label, command)
    record(repo, "checks_completed")
    notice(repo, result, "check_completed", detail=True)
    return result


def _run_check(repo, task_id, revision, agent, label, command):
    """CLI only. Never accept executable commands from a stored handoff or MCP."""
    key = identifier(task_id)
    label = clean(label, 100, True)
    agent = clean(agent, 64, True)
    if not command:
        raise ValueError("Pass a validation command after --")
    with database(repo) as db:
        task = load(db, key)
        require_revision(task, revision)
        prior = task["snapshot"]
        reviewed = snapshot(repo, prior["files"], recorded=prior)
        before = snapshot(repo, prior["files"], exhaustive=True)
        if (
            task.get("check", {}).get("exit_code", 0) is None
            or invalid(repo, prior, reviewed)
            or not before["files"]
            or before["gaps"]
            or task.get("recovery")
        ):
            raise ValueError("Checkpoint current files before checking")
        task["snapshot"] = before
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
        current = not invalid(
            repo, before, snapshot(repo, before["files"], exhaustive=True)
        )
        task["check"]["stable"] = current
        receipt = save(db, task, agent)
        receipt.update(exit_code=code, current=current)
        return receipt


def observe(repo, task_id, name, agent_id="hook"):
    """Save an edit marker without accepting a new snapshot or carrying a pass forward."""
    repo = repo.resolve()
    key = identifier(task_id)
    if not name or len(name) > 240:
        raise ValueError("Expected a relative file path")
    digest = fingerprint(repo, name)
    with database(repo) as db:
        db.execute("BEGIN IMMEDIATE")
        task = load(db, key)
        if task["status"] not in {"active", "paused", "blocked"}:
            raise ValueError("No open task")
        previous = task["snapshot"]
        if (
            previous["worktree"] != str(repo)
            or previous["branch"] != snapshot(repo, [])["branch"]
        ):
            raise ValueError("Different worktree or branch")
        changes = task.setdefault("recovery", {}).setdefault("edits", {})
        if changes.get(name) == digest:
            return {"id": key, "revision": task["revision"], "unchanged": True}
        if len(changes) >= 16 and name not in changes:
            task["recovery"]["truncated"] = True
        else:
            changes[name] = digest
        if task.get("check", {}).get("exit_code", 0) is None:
            task["recovery"]["pending_check"] = task["check"]["label"]
        task.pop("check", None)
        return save(db, task, agent_id)
