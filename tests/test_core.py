import subprocess
import sys
import time

import pytest

from aictx.mcp.core import TOOLS, call
from aictx.scaffold import init_transfer_scaffold
from aictx.transfer import observe, perform, run_check


@pytest.fixture
def repo(tmp_path):
    init_transfer_scaffold(tmp_path, True)
    return tmp_path


def test_core_flow(repo):
    assert set(TOOLS) == {
        "aictx_" + name
        for name in ("resume", "checkpoint", "finalize", "recall", "status")
    }

    def invoke(name, **args):
        return call(repo, "aictx_" + name, args, "test")

    assert invoke("resume", goal="new") == {"continuity": False}
    assert "error" in invoke("resume", goal="new", task_id="a")
    assert "error" in invoke("checkpoint", task_id="a", revision=False, goal="new")
    assert "error" in invoke("resume", task_id="a", repo="/tmp")
    assert (
        invoke(
            "checkpoint", task_id="a", goal="New task", revision=0, failure="missing"
        )["revision"]
        == 1
    )
    assert invoke("resume", goal=" NEW  task ")["reported"]["failure"] == "missing"
    invoke("checkpoint", task_id="b", goal="new task", revision=0)
    assert invoke("resume", goal="new task")["reason"] == "ambiguous"
    assert (
        invoke("finalize", task_id="a", revision=1, status="success", summary="fixed")[
            "revision"
        ]
        == 2
    )
    assert invoke("resume", goal="new task")["id"] == "b"
    assert "failure" not in invoke("resume", task_id="a")["reported"]
    assert (
        invoke("recall", task_id="a", revision=1)["historical"]["reported"]["failure"]
        == "missing"
    )
    assert len(invoke("status")["tasks"]) == 2


@pytest.mark.parametrize(
    "file,source,dep",
    [
        ("a.py", "import b", "c.py"),
        ("a.ts", "import './lib'", "lib/index.ts"),
        ("a.rb", "require_relative 'lib/c'", "lib/c.rb"),
        ("A.java", "import pkg.C;", "src/main/java/pkg/C.java"),
        ("a.py", "pass", "pyproject.toml"),
    ],
)
def test_dependency(repo, file, source, dep):
    (repo / file).write_text(source)
    (repo / "b.py").write_text("import c")
    (repo / dep).parent.mkdir(exist_ok=True, parents=True)
    (repo / dep).write_text("")
    perform(repo, "start", task_id="a", goal="fix", files=[file])
    run_check(repo, "a", 1, "t", "ok", [sys.executable, "-c", "pass"])
    assert "verified" in perform(repo, "resume", task_id="a")
    (repo / dep).write_text("changed")
    result = perform(repo, "resume", task_id="a")
    assert "verified" not in result and dep in result["inferred"]["changed_files"]


def test_git_diff_and_new_config(repo):
    def git(*args):
        subprocess.run(
            ["git", "-c", "user.name=A", "-c", "user.email=a@example.invalid", *args],
            cwd=repo,
            check=True,
        )

    git("init", "-b", "main")
    (repo / "a.py").write_text("pass")
    git("add", "a.py")
    git("commit", "-m", "init")
    perform(repo, "start", task_id="a", goal="fix", files=["a.py"])
    run_check(repo, "a", 1, "t", "ok", [sys.executable, "-c", "pass"])
    (repo / "doc").write_text("help")
    git("add", "doc")
    git("commit", "-m", "doc")
    assert "verified" in perform(repo, "resume", task_id="a")
    (repo / "pytest.ini").touch()
    assert "verified" not in perform(repo, "resume", task_id="a")
    (repo / "pytest.ini").unlink()
    (repo / "a.py").write_text("changed")
    git("commit", "-am", "code")
    (repo / "a.py").write_text("pass")
    assert "head" in perform(repo, "resume", task_id="a")["inferred"]["review_required"]


def test_observer(repo, tmp_path):
    perform(repo, "start", task_id="a", goal="fix", failure="old")
    (repo / "file").touch()
    observe(repo, "a", "file")
    assert perform(repo, "resume", task_id="a")["recovery"]["edited"] == ["file"]
    assert observe(repo, "a", "file")["unchanged"]
    with pytest.raises(ValueError, match="Review"):
        perform(repo, "checkpoint", task_id="a", revision=2)
    perform(repo, "checkpoint", task_id="a", revision=2, files=["file"])
    assert not perform(repo, "resume", task_id="a")["reported"]
def test_killed_runner(repo):
    (repo / "a.py").touch()
    perform(repo, "start", task_id="a", goal="fix", files=["a.py"])
    cmd = [
        sys.executable,
        "-m",
        "aictx",
        "transfer",
        "check",
        "a",
        "--repo",
        str(repo),
        "--revision",
        "1",
        "--label",
        "slow",
        "--",
        sys.executable,
        "-c",
        "import time,pathlib;pathlib.Path('started').touch();time.sleep(2)",
    ]
    with subprocess.Popen(cmd) as child:
        try:
            for _ in range(200):
                if (repo / "started").exists():
                    break
                time.sleep(0.02)
            assert (repo / "started").exists()
        finally:
            child.kill()
    res = perform(repo, "resume", task_id="a")
    assert "verified" not in res and res["recovery"]["pending_check"] == "slow"


def test_index_handles_existing_and_subsequent_writers(repo):
    perform(repo, "start", task_id="old", goal="Straße")
    assert perform(repo, "resume", goal="STRASSE")["id"] == "old"
    perform(repo, "start", task_id="new", goal="New")
    assert perform(repo, "resume", goal="new")["id"] == "new"
    with pytest.raises(ValueError):
        perform(repo, "resume", task_id="old", goal="new")


def test_syntax_error_keeps_failure_not_evidence(repo):
    (repo / "a.py").write_text("if !")
    perform(
        repo, "start", task_id="bug", goal="debug", files=["a.py"], failure="bad syntax"
    )
    res = perform(repo, "resume", task_id="bug")
    assert res["reported"]["failure"] == "bad syntax" and "verified" not in res
    with pytest.raises(ValueError):
        run_check(repo, "bug", 1, "t", "ok", [sys.executable, "-c", "pass"])


def test_nested_python_imports(repo):
    (repo / "a.py").write_text("""def f(x):
    try:
        match x:
            case 1:
                import first
    except Exception:
        import second
    else:
        import third
    finally:
        import fourth
""")
    paths = {name + ".py" for name in ("first", "second", "third", "fourth")}
    for path in paths:
        (repo / path).touch()
    perform(repo, "start", task_id="a", goal="fix", files=["a.py"])
    assert (
        set(
            perform(repo, "resume", task_id="a", full=True)["checkpoint"]["snapshot"][
                "dependencies"
            ]
        )
        == paths
    )
