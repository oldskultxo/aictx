"""Private state and reversible integration rules in Git's common info/exclude."""

import hashlib
from contextlib import contextmanager
import subprocess
from pathlib import Path


def run(repo, *args):
    try:
        result = subprocess.run(
            ["git", *args], cwd=repo, capture_output=True, timeout=10
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError("Git check timed out") from exc
    if result.returncode:
        raise ValueError(result.stderr.decode(errors="replace") or "Git check failed")
    return result.stdout


def tracked(repo, paths):
    # Also protect tracked paths missing from the working tree.
    names = run(repo, "ls-files", "-z", "--", ".aictx", *sorted(paths))
    entries = {
        name.decode(errors="surrogateescape") for name in names.split(b"\0") if name
    }
    if any(n == ".aictx" or n.startswith(".aictx/") for n in entries):
        raise ValueError("Private .aictx state is tracked. Review the Git index first.")
    return entries


def exclude_path(repo):
    common = run(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")
    path = Path(common.decode().rstrip("\n")) / "info" / "exclude"
    if not path.is_absolute() or path.resolve() != path or path.is_symlink():
        raise ValueError("Refusing linked Git exclusions")
    return path


@contextmanager
def locked(repo):
    path = exclude_path(repo)
    path.parent.mkdir(exist_ok=True)
    lock = path.with_name("exclude.lock")
    with lock.open("xb"):
        try:
            yield path
        finally:
            lock.unlink()


def private_rule(original):
    data = original or b""
    if b"/.aictx/" not in data.splitlines():
        if data and not data.endswith(b"\n"):
            data += b"\n"
        data += b"/.aictx/\n"
    return data


def rules(repo, original, previous, current):
    data = private_rule(original)
    # Linked worktrees share this file. Never remove another checkout's block.
    directory = run(repo, "rev-parse", "--absolute-git-dir")
    key = hashlib.sha256(directory).hexdigest()[:20].encode()
    header = b"# AICTX local " + key + b"\n"

    def block(names):
        return (
            header
            + b"".join(b"/" + n.encode() + b"\n" for n in sorted(names))
            + b"# AICTX end\n"
        )

    if header in data:
        if not previous or data.count(header) != 1 or block(previous) not in data:
            raise ValueError("Review modified AICTX rules in Git info/exclude")
        if previous == current:
            return data
        data = data.replace(block(previous), b"", 1)
    if current:
        if data and not data.endswith(b"\n"):
            data += b"\n"
        data += block(current)
    return data


def verify(repo, names):
    exposed = run(
        repo,
        "ls-files",
        "--others",
        "--exclude-standard",
        "-z",
        "--",
        ".aictx",
        *sorted(names),
    )
    if exposed:
        raise ValueError("Git rules expose local files. Review .gitignore first.")


def visible_elsewhere(repo, names):
    """Do not hide an existing untracked file in another linked checkout."""
    if not names:
        return set()
    visible = set()
    for field in run(repo, "worktree", "list", "--porcelain", "-z").split(b"\0"):
        if not field.startswith(b"worktree "):
            continue
        other = Path(field[9:].decode(errors="surrogateescape"))
        if other == repo or not (other / ".git").exists():
            continue
        output = run(
            other,
            "ls-files",
            "--others",
            "--exclude-standard",
            "-z",
            "--",
            *sorted(names),
        )
        visible.update(output.decode(errors="surrogateescape").split("\0"))
    return names.intersection(visible)
