import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest

from aictx.mcp.server import handle_request
from aictx.scaffold import init_repo_scaffold
from aictx.transfer import perform, run_check


@pytest.fixture
def repo(tmp_path):
    init_repo_scaffold(tmp_path, update_gitignore=True)
    (tmp_path / "parser.py").write_text("x = 0")
    return tmp_path


def cli(repo, *args, expected=0):
    p = subprocess.run(
        [sys.executable, "-m", "aictx", *args],
        cwd=repo,
        text=True,
        capture_output=True,
        check=False,
    )
    assert p.returncode == expected, p.stderr
    return json.loads(p.stdout)


def start(repo, key="parse"):
    return perform(
        repo,
        "start",
        task_id=key,
        goal="Fix parser",
        files=["parser.py"],
        agent_id="claude",
    )


def resume(repo):
    return perform(repo, "resume", task_id="parse")


def test_cross_agent_isolation_and_conflicts(repo):
    start(repo)
    with pytest.raises(ValueError):
        start(repo)
    perform(
        repo,
        "checkpoint",
        task_id="parse",
        revision=1,
        status="blocked",
        failure="ValueError",
        next_action="Handle empty input",
        agent_id="claude",
    )
    perform(repo, "start", task_id="vat", goal="VAT", depends_on=["parse"])
    other = perform(repo, "resume", task_id="vat", agent_id="codex")
    assert other["depends_on"] == ["parse"]
    assert other["files"] == [] and other["reported"] == {}
    data = resume(repo)
    assert data["agent"] == "claude" and data["reported"]["failure"] == "ValueError"
    assert len(perform(repo, "list")["tasks"]) == 2
    with pytest.raises(ValueError, match="Revision"):
        perform(
            repo,
            "finish",
            task_id="parse",
            revision=1,
            summary="stale",
            status="success",
        )
    perform(
        repo,
        "finish",
        task_id="parse",
        revision=2,
        summary="Tests passed",
        status="success",
        agent_id="codex",
    )
    assert "verified" not in resume(repo)


def test_atomic_update(repo):
    start(repo)

    def write(n):
        try:
            perform(repo, "checkpoint", task_id="parse", revision=1, summary=str(n))
            return True
        except ValueError:
            return False

    with ThreadPoolExecutor(4) as pool:
        assert sum(pool.map(write, range(4))) == 1
    assert resume(repo)["revision"] == 2


def test_cli_checks_have_real_exit_codes_and_invalidate(repo):
    cli(
        repo,
        "transfer",
        "start",
        "parse",
        "--goal",
        "Fix parser",
        "--file",
        "parser.py",
    )

    def check(rev, code):
        return cli(
            repo,
            "transfer",
            "check",
            "parse",
            "--revision",
            str(rev),
            "--label",
            "suite",
            "--",
            sys.executable,
            "-c",
            f"raise SystemExit({code})",
            expected=code,
        )

    assert check(1, 3)["exit_code"] == 3
    assert "verified" not in resume(repo)
    assert check(3, 0)["revision"] == 5
    assert resume(repo)["verified"]["process_exited_zero"] == "suite"
    (repo / "parser.py").write_text("changed")
    data = resume(repo)
    assert "verified" not in data and "reported" not in data
    assert data["inferred"]["changed_files"] == ["parser.py"]
    perform(repo, "checkpoint", task_id="parse", revision=5)
    assert "check" not in resume(repo)["observed"]


def test_interrupted_check_survives(repo):
    start(repo)
    with pytest.raises(FileNotFoundError):
        run_check(repo, "parse", 1, "runner", "test", [str(repo / "missing")])
    data = resume(repo)
    assert data["observed"]["check"]["exit_code"] is None
    assert "verified" not in data and data["revision"] == 2


def test_branch_change_even_without_file_changes(repo):
    subprocess.run(["git", "init", "-q", "-b", "first"], cwd=repo, check=True)
    start(repo)
    subprocess.run(["git", "switch", "--orphan", "another"], cwd=repo, check=True)
    assert "branch" in resume(repo)["inferred"]["review_required"]


@pytest.mark.parametrize(
    "file", ["../outside", "/tmp/file", ".git/config", ".aictx/state.json", "."]
)
def test_untrusted_paths(repo, file):
    with pytest.raises(ValueError):
        perform(repo, "start", task_id="a", goal="x", files=[file])


def test_symlink_and_redaction(repo):
    (repo / "link").symlink_to(repo / "parser.py")
    with pytest.raises(ValueError):
        perform(repo, "start", task_id="a", goal="test", files=["link"])
    perform(
        repo,
        "start",
        task_id="a",
        goal="token=secretvalue",
        files=[str(i) + "a" * 210 for i in range(16)],
    )
    small = perform(repo, "resume", task_id="a")
    assert len(json.dumps(small)) < 2400 and "files" in small["omitted"]
    assert "secretvalue" not in json.dumps(small)
    assert len(perform(repo, "resume", task_id="a", full=True)["files"]) == 16


def test_mcp_stdio_and_permissions(repo):
    def req(**kwargs):
        return {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "aictx_transfer", "arguments": kwargs},
        }

    request = req(action="start", task_id="parse", goal="Fix parser", agent_id="claude")
    assert handle_request(request, repo=str(repo), profile="readonly")["result"][
        "isError"
    ]
    raw = subprocess.run(
        [
            sys.executable,
            "-m",
            "aictx",
            "mcp-server",
            "--repo",
            str(repo),
            "--profile",
            "standard",
        ],
        text=True,
        input=json.dumps(request) + "\n",
        capture_output=True,
        check=True,
    )
    data = json.loads(raw.stdout)["result"]
    assert not data["isError"] and "structuredContent" not in data
    assert resume(repo)["agent"] == "claude"
    for args in (
        {"action": "check", "task_id": "parse"},
        {"action": "list", "repo": str(repo.parent)},
    ):
        assert handle_request(req(**args), repo=str(repo), profile="full")["result"][
            "isError"
        ]


def test_classic_unrelated_blocked_task(repo):
    cli(repo, "resume", "--task", "Fix parser to accept empty strings", "--json")
    cli(
        repo,
        "finalize",
        "--task",
        "Fix parser to accept empty strings",
        "--status",
        "failure",
        "--summary",
        "Parser fails",
        "--files-edited",
        "parser.py",
        "--error",
        "ValueError",
        "--json",
    )
    data = cli(
        repo, "resume", "--task", "Add VAT support to invoices in billing.py", "--json"
    )
    assert data["execution_contract"]["edit_scope"]["primary"] == []
    assert data["capsule"]["first_action"]["path"] != "parser.py"


def test_classic_summary_is_reported(repo):
    cli(repo, "resume", "--task", "Fix parser", "--json")
    cli(
        repo,
        "finalize",
        "--status",
        "success",
        "--summary",
        "Run test_parser",
        "--json",
    )
    data = cli(repo, "resume", "--task", "Fix parser", "--json")
    assert "Run test_parser" in data["capsule"]["reported"]
    assert "Run test_parser" not in data["capsule"]["validated"]


def test_init_switch_and_repair(tmp_path, monkeypatch):
    from aictx.core_runtime import repair_repo_runtime_contract

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    work = tmp_path / "work"
    work.mkdir()
    (work / "AGENTS.md").write_text("Project rules\n")
    for args, transfer in [
        ([], True),
        (["--workflow", "classic"], False),
        ([], False),
        (["--workflow", "transfer"], True),
    ]:
        subprocess.run(
            [sys.executable, "-m", "aictx", "init", "--yes", "--no-register", *args],
            cwd=work,
            check=True,
            capture_output=True,
        )
        repair_repo_runtime_contract(work)
        for file in ("AGENTS.md", "CLAUDE.md", ".github/copilot-instructions.md"):
            text = (work / file).read_text()
            assert ("aictx transfer resume" in text) == transfer
            if transfer:
                assert len(text.encode()) < 950
        assert (work / "AGENTS.md").read_text().startswith("Project rules")


def test_revision_history_and_authorship(repo):
    start(repo)
    perform(
        repo,
        "checkpoint",
        task_id="parse",
        revision=1,
        decision="Keep zero",
        agent_id="claude",
    )
    perform(
        repo,
        "finish",
        task_id="parse",
        revision=2,
        status="success",
        summary="Updated",
        agent_id="codex",
    )
    current = resume(repo)
    assert current["sources"]["decision"] == {"revision": 2, "agent": "claude"}
    assert current["sources"]["summary"]["agent"] == "codex"
    old = perform(repo, "history", task_id="parse", revision=2)["historical"]
    assert old["status"] == "active" and "summary" not in old["reported"]
    for rev in range(3, 22):
        perform(repo, "checkpoint", task_id="parse", revision=rev)
    assert len(perform(repo, "history", task_id="parse")["revisions"]) == 20
    with pytest.raises(ValueError):
        perform(repo, "history", task_id="parse", revision=1)


def test_check_preserves_child_arguments_and_requires_separator():
    from aictx.cli import build_parser

    parser = build_parser()
    args = ["transfer", "check", "parse", "--revision", "1", "--label", "syntax"]
    child = ["python", "-c", "print('a b')", "--", "--repo", "other"]
    parsed = parser.parse_args([*args, "--", *child])
    assert parsed.argv == child
    assert parsed.repo == "."
    with pytest.raises(SystemExit):
        parser.parse_args([*args, *child])
