import json
import subprocess
import sys

import pytest

from aictx.decisions_cli import add, inspect
from aictx.mcp.core import call
from aictx.scaffold import init_transfer_scaffold
from aictx.transfer import perform, run_check


def git(repo, *args):
    return subprocess.check_output(
        [
            "git",
            "-C",
            repo,
            "-c",
            "user.name=A",
            "-c",
            "user.email=a@example.invalid",
            *args,
        ],
        text=True,
    ).strip()


def cli(repo, *args):
    return subprocess.run(
        [sys.executable, "-m", "aictx", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, "init", "-b", "main")
    (tmp_path / "a.py").write_text("import b\n")
    (tmp_path / "b.py").write_text("VALUE=1\n")
    (tmp_path / "test_a.py").write_text("import b\nassert b.VALUE==1\n")
    (tmp_path / "other.py").touch()
    result = cli(
        tmp_path,
        "decision",
        "add",
        "D9",
        "--why",
        "Use one",
        "--file",
        "a.py",
        "--include-imports",
        "--test",
        "test_a.py",
    )
    assert result.returncode == 0, result.stderr
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-m", "init")
    return tmp_path


def test_ci_detects_dependency_and_selects_only_mapped_tests(repo):
    assert not (repo / ".aictx").exists()
    assert not (repo / "AGENTS.md").exists()
    assert cli(repo, "decision", "check").stdout == ""
    (repo / "other.py").write_text("unrelated")
    assert cli(repo, "decision", "check", "--run", "nonexistent").returncode == 0
    (repo / "b.py").write_text("VALUE=2\n")
    checks = cli(repo, "decision", "check")
    assert json.loads(checks.stdout) == [
        {"id": "D9", "matches": ["b.py"], "tests": ["test_a.py"], "why": "Use one"}
    ]
    cmd = ["decision", "check", "--run", sys.executable, "-B"]
    assert cli(repo, *cmd).returncode == 1
    git(repo, "add", "b.py")
    assert cli(repo, *cmd).returncode == 1
    git(repo, "commit", "-m", "break")
    assert (
        cli(
            repo, "decision", "check", "--base", "HEAD^", "--run", sys.executable, "-B"
        ).returncode
        == 1
    )
    assert cli(repo, "decision", "check", "--base", "missing-commit").returncode == 2
    (repo / "b.py").write_text("VALUE=1\n")
    assert cli(repo, *cmd).returncode == 0


def test_clean_clone_and_mcp(repo, tmp_path_factory):
    clone = tmp_path_factory.mktemp("clone")
    git(clone, "clone", "-q", str(repo), ".")
    assert (
        json.loads(cli(clone, "decision", "show", "--file", "a.py").stdout)[0]["why"]
        == "Use one"
    )
    assert (
        call(str(clone), "aictx_recall", {"files": ["b.py"]}, "agent")["decisions"][0][
            "id"
        ]
        == "D9"
    )
    assert call(str(clone), "aictx_recall", {"files": ["other.py"]}, "agent") == {
        "decisions": []
    }
    assert "error" in call(
        str(clone), "aictx_recall", {"files": ["a.py"], "task_id": "a"}, "agent"
    )
    assert git(clone, "status", "--porcelain") == ""


def test_reject_bad_cards_and_paths(repo):
    for path in ("../a.py", "/tmp/x", ".git/config", "missing.py", "./a.py"):
        with pytest.raises(ValueError):
            add(repo, "bad", "why", [path], ["test_a.py"])
    (repo / "link.py").symlink_to("b.py")
    with pytest.raises(ValueError):
        add(repo, "bad", "why", ["a.py"], ["link.py"])
    with pytest.raises(FileExistsError):
        add(repo, "D9", "why", ["a.py"], ["test_a.py"])
    path = repo / ".aictx-decisions/D9.json"
    card = json.loads(path.read_text())
    path.write_text(json.dumps({**card, "run": "touch injected"}))
    assert cli(repo, "decision", "check", "--run", sys.executable).returncode == 2
    assert not (repo / "injected").exists()
    path.unlink()
    assert cli(repo, "decision", "check").returncode == 2


def test_dedup_and_missing_test(repo):
    add(repo, "second", "two", ["other.py"], ["test_a.py"])
    assert inspect(repo, base="HEAD")[0][0]["id"] == "second"
    result, code = inspect(repo, runner=[sys.executable, "-B"])
    assert result["tests"] == ["test_a.py"] and code == 0
    (repo / "test_a.py").unlink()
    assert cli(repo, "decision", "check").returncode == 2


def test_brief_keeps_drift(repo):
    init_transfer_scaffold(repo, True)
    perform(
        repo, "start", task_id="work", files=["a.py"], goal="fix", decision="Keep one"
    )
    args = ["transfer", "resume", "work", "--brief"]
    data = json.loads(cli(repo, *args).stdout)
    assert data["reported"]["decision"] == "Keep one" and "updated" not in data
    (repo / "b.py").write_text("VALUE=2")
    drift = json.loads(cli(repo, *args).stdout)
    assert drift["inferred"]["changed_files"] == ["b.py"] and "reported" not in drift
    assert cli(repo, *args, "--full").returncode == 2


@pytest.mark.parametrize(
    "file,src,dep",
    [
        (
            "entry.py",
            'import importlib\nimportlib.import_module("target")',
            "target.py",
        ),
        ("entry.py", '__import__("target")', "target.py"),
        ("entry.ts", 'import {value} from "@/target"', "src/target.ts"),
        ("entry.rb", 'require "target"', "lib/target.rb"),
        (
            "Entry.java",
            "import static service.Target.value;",
            "src/main/java/service/Target.java",
        ),
        (
            "Entry.java",
            "import static service.Target.*;",
            "src/main/java/service/Target.java",
        ),
        (
            "service/Entry.java",
            "package service; class Entry {Target t;}",
            "service/Target.java",
        ),
    ],
)
def test_withdraw_changed_import(tmp_path, file, src, dep):
    init_transfer_scaffold(tmp_path, True)
    for name in (file, dep):
        (tmp_path / name).parent.mkdir(exist_ok=True, parents=True)
    (tmp_path / file).write_text(src)
    (tmp_path / dep).write_text("original")
    perform(tmp_path, "start", task_id="work", goal="fix", files=[file])
    run_check(tmp_path, "work", 1, "agent", "test", [sys.executable, "-c", "pass"])
    assert "verified" in perform(tmp_path, "resume", task_id="work")
    (tmp_path / dep).write_text("edited")
    data = perform(tmp_path, "resume", task_id="work")
    assert "verified" not in data and dep in data["inferred"]["changed_files"]
