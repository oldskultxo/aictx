import json
import sqlite3
import subprocess
import time

import pytest

from aictx import assist, automatic, workspace
from aictx.mcp.server import handle_request
from aictx.setup import setup, LEGACY
from aictx.team import execute
from aictx.transfer import perform


def git(repo, *args):
    subprocess.run(
        ["git", "-c", "user.name=test", "-c", "user.email=test@example.invalid", *args],
        cwd=repo,
        check=True,
        capture_output=True,
    )


@pytest.fixture
def trees(tmp_path):
    a, b, c = [tmp_path / name for name in "ABC"]
    a.mkdir()
    git(a, "init", "-q", "-b", "alpha")
    (a / "a.py").write_text("import b")
    (a / "b.py").write_text("rate=1")
    git(a, "add", ".")
    git(a, "commit", "-qm", "fixture")
    for tree in (b, c):
        git(a, "worktree", "add", "-b", tree.name, str(tree))
    for tree in (a, b, c):
        setup(tree, ["claude", "codex"])
    return a, b, c


def edit(repo, client, phase="before", sid="one"):
    return automatic.context(
        repo, client, {"session_id": sid}, phase, ["a.py"], "smart"
    )


def test_interrupted_edit_and_release(trees):
    a, b, c = trees
    edit(a, "claude")
    (a / "a.py").write_text("half done")
    data = assist.discover(a, sender="claude")
    assert data["outcome"] == "partial"
    row = data["observations"][0]
    assert row["pending"] and not row["matching_content"]
    assert assist.discover(c)["outcome"] == "none"
    with pytest.raises(ValueError, match="reserved"):
        edit(a, "codex")
    assert "integration risk" in edit(b, "codex")
    with pytest.raises(ValueError):
        workspace.release_stopped(b, row["session"], True)
    with pytest.raises(ValueError):
        workspace.release_stopped(a, row["session"], False)
    assert workspace.release_stopped(a, row["session"], True)["released"] == 1
    assert "integration risk" in edit(a, "codex")
    assert len(workspace.overview(c)["sessions"]) == 3
    git(a, "worktree", "remove", "--force", str(b))
    assert any(not s["checkout_present"] for s in workspace.overview(c)["sessions"])


def test_checkpoint_cadence(trees):
    a, _, _ = trees
    for i in range(1, 7):
        edit(a, "codex")
        (a / "a.py").write_text(str(i))
        message = edit(a, "codex", "after")
        assert bool(message) == (i == 5)
        assert not edit(a, "codex", "after")
    assert assist.discover(a)["observations"][0]["matching_content"]


def test_branch_switch(trees):
    a, _, _ = trees
    perform(a, "start", task_id="R", goal="work", files=["a.py"], agent_id="claude")
    edit(a, "codex")
    git(a, "switch", "-c", "other")
    assert assist.discover(a)["outcome"] == "none"
    assert not perform(a, "resume", goal="work")["continuity"]
    with pytest.raises(ValueError, match="branch"):
        perform(a, "checkpoint", task_id="R", revision=1, agent_id="codex")
    git(a, "switch", "alpha")
    assert assist.discover(a)["task"]["id"] == "R"


def test_exclusive_tasks_with_parallel_team_edits(trees):
    a, b, c = trees
    for tree in trees:
        execute(
            tree, "add", task_id=tree.name, goal="Work", files=["a.py"], agent_id="lead"
        )
    execute(a, "claim", task_id="A", agent_id="claude")
    with pytest.raises(ValueError, match="unavailable"):
        execute(b, "claim", task_id="A", agent_id="codex")
    assert (
        execute(b, "claim", task_id="B", agent_id="codex")["integration_warnings"][0][
            "task"
        ]
        == "A"
    )
    assert execute(a, "before", task_id="A", agent_id="claude", files=["a.py"])[
        "integration_warnings"
    ]
    assert assist.discover(c)["task"]["id"] == "C"
    assert "integration risk" in edit(c, "claude")
    with pytest.raises(ValueError, match="reserved"):
        execute(c, "claim", task_id="C", agent_id="codex")
    assert len(workspace.overview(c)["tasks"]) == 3


def test_scoped_reports(trees):
    a, b, c = trees
    request = {
        "method": "tools/call",
        "params": {
            "name": "aictx_assist",
            "arguments": {
                "action": "share",
                "task_id": "A",
                "files": ["a.py"],
                "note": "Use profile local",
            },
        },
    }
    result = handle_request(request, repo=str(a), agent_id="claude", profile="team")[
        "result"
    ]
    assert not result["isError"]
    report = assist.discover(b, files=["a.py"])["findings"][0]
    assert (
        report["source"]["agent"] == "claude"
        and report["reported"] == "Use profile local"
    )
    assert (
        "verified" not in report and not workspace.recall(c, files=["b.py"])["findings"]
    )
    (c / "b.py").write_text("rate=2")
    stale = workspace.recall(c, files=["a.py"])["findings"][0]
    assert stale["status"] == "review_required" and "reported" not in stale
    (b / "b.py").unlink()
    assert "reported" not in workspace.recall(b, files=["a.py"])["findings"][0]
    with pytest.raises(ValueError):
        workspace.share(
            a, task_id="A", agent_id="claude", files=["missing"], note="hint"
        )


def test_old_board_and_guidance(trees):
    a, _, _ = trees
    path = a / ".git/aictx-team/board.sqlite3"
    path.parent.mkdir(exist_ok=True)
    with sqlite3.connect(path) as db:
        db.execute(
            "CREATE TABLE edits(owner TEXT,path TEXT,digest TEXT,expires INTEGER,updated INTEGER,PRIMARY KEY(owner,path))"
        )
        db.execute(
            "INSERT INTO edits VALUES('old','a.py','x',?,1)", (time.time() + 300,)
        )
        db.execute("UPDATE edits SET updated=?", (time.time(),))
    with pytest.raises(ValueError, match="reserved"):
        edit(a, "codex")
    assert not assist.discover(a)["observations"]
    guidance = a / "AGENTS.md"
    guidance.write_text(LEGACY.replace("{client}", "codex") + "\n")
    setup(a)
    assert "milestone" in guidance.read_text()
    setup(a, remove=True)
    assert not guidance.exists()


def test_published_worktree_protocol():
    from pathlib import Path
    import sys

    root = Path(__file__).resolve().parents[1]
    result = subprocess.check_output(
        [sys.executable, root / "benchmarks/worktrees.py"], text=True
    )
    assert result == (root / "benchmarks/results/worktrees.csv").read_text()
