import json
import os
import subprocess
import sys
import tomllib
from concurrent.futures import ThreadPoolExecutor
from io import StringIO
from pathlib import Path

import pytest

from aictx import assist, automatic
from aictx.activity import report
from aictx.decisions_cli import add
from aictx.mcp.server import handle_request
from aictx.setup import setup, visibility
from aictx.team import execute
from aictx.team_hooks import CONFIG, EVENTS, configured, hook
from aictx.transfer import perform


@pytest.fixture
def repo(tmp_path, monkeypatch):
    for k in os.environ.copy():
        if k.startswith("AICTX_"):
            monkeypatch.delenv(k)
    subprocess.run(["git", "init", "-b", "main", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "a.py").write_text("import b")
    (tmp_path / "b.py").write_text("value=1")
    return tmp_path.resolve()


def test_auto_setup(repo, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda x: x if x == "claude" else None)
    assert setup(repo)["clients"] == ["claude"]
    assert configured(repo, "claude")
    assert not configured(repo, "codex")
    assert setup(repo)["changed"] == []


def test_install_and_remove(repo):
    toml = repo / ".codex/config.toml"
    toml.parent.mkdir()
    toml.write_text('# comment\n[custom]\nname="one"\n')
    mcp = repo / ".mcp.json"
    mcp.write_text('{"mcpServers":{"other":{"command":"my_server"}}}')
    (repo / "AGENTS.md").write_text("Custom\n")
    setup(repo, list(CONFIG), shared=True)
    assert setup(repo)["changed"] == []
    assert all(configured(repo, c) for c in CONFIG)
    assert tomllib.loads(toml.read_text())["mcp_servers"]["aictx"]["args"][-1] == "team"
    assert json.loads(mcp.read_text())["mcpServers"]["other"]["command"] == "my_server"
    visibility(repo, "silent")
    assert setup(repo)["visibility"] == "silent"
    setup(repo, remove=True)
    assert (repo / "AGENTS.md").read_text() == "Custom\n"
    assert toml.read_text() == '# comment\n[custom]\nname="one"\n'
    assert list(json.loads(mcp.read_text())["mcpServers"]) == ["other"]
    assert not any(configured(repo, c) for c in CONFIG)
    assert (repo / ".aictx/state.json").exists()


@pytest.mark.parametrize(
    "data", ['{"mcpServers":{"aictx":{"command":"other"}}}', "{bad"]
)
def test_settings_conflict_no_partial_install(repo, data):
    (repo / ".mcp.json").write_text(data)
    with pytest.raises(ValueError):
        setup(repo, list(CONFIG), shared=True)
    assert not (repo / "AGENTS.md").exists()
    assert not (repo / ".aictx").exists()
    assert (repo / ".mcp.json").read_text() == data
    setup(repo, ["claude"], no_mcp=True)
    assert configured(repo, "claude")


def test_linked_path_rejected(repo):
    (repo / ".codex").symlink_to(repo.parent, target_is_directory=True)
    with pytest.raises(ValueError):
        setup(repo, ["codex"])


def event(repo, client, sid, path="a.py"):
    data = {"cwd": str(repo), "session_id": sid}
    if client == "claude":
        data.update(tool_name="Write", tool_input={"file_path": str(repo / path)})
    elif client == "codex":
        data.update(
            tool_name="apply_patch",
            tool_input={
                "command": f"*** Begin Patch\n*** Update File: {path}\n*** End Patch"
            },
        )
    else:
        data.update(
            sessionId=data.pop("session_id"),
            toolName="edit",
            toolArgs=json.dumps({"path": path}),
        )
    return data


def fire(monkeypatch, repo, client, sid, phase, path="a.py", **fields):
    monkeypatch.setattr(
        sys, "stdin", StringIO(json.dumps({**event(repo, client, sid, path), **fields}))
    )
    result = hook(client, phase) or {}
    return result.get("hookSpecificOutput", result)


@pytest.mark.parametrize("client", list(CONFIG))
def test_native_session(repo, monkeypatch, client):
    setup(repo, [client])

    def emit(phase, sid="one"):
        return fire(monkeypatch, repo, client, sid, phase)

    assert not emit("start")
    assert not emit("before")
    (repo / "a.py").write_text("change")
    assert not emit("after")
    assert not emit("after")
    assert emit("before", "two")["permissionDecision"] == "deny"
    assert report(repo)["counts"] == {
        "hook_start_" + client: 1,
        "file_observations": 1,
        "reservation_conflicts": 1,
    }
    found = assist.discover(repo, sender=client)
    assert found["observations"][0]["matching_content"]
    (repo / "a.py").write_text("external")
    assert not assist.discover(repo)["observations"][0]["matching_content"]
    assert emit("before", "")["permissionDecision"] == "deny"
    now = automatic.time.time()
    monkeypatch.setattr(automatic.time, "time", lambda: now + 301)
    assert not emit("before", "two")


def test_modes(repo, monkeypatch):
    setup(repo, list(CONFIG))
    add(repo, "refund", "Payment rule", ["a.py"], ["b.py"])
    assert (
        "Payment rule"
        in fire(monkeypatch, repo, "claude", "s", "before")["additionalContext"]
    )
    visibility(repo, "silent")
    assert (
        "mention"
        not in fire(monkeypatch, repo, "claude", "s", "before")["additionalContext"]
    )
    assert (
        fire(monkeypatch, repo, "copilot", "s", "before")["permissionDecision"]
        == "deny"
    )
    visibility(repo, "verbose")
    assert (
        "enabled" in fire(monkeypatch, repo, "codex", "s", "start")["additionalContext"]
    )
    assert (
        "before"
        in fire(monkeypatch, repo, "codex", "s", "before", "b.py")["additionalContext"]
    )


def test_manual_and_auto(repo, monkeypatch):
    setup(repo, list(CONFIG))
    execute(repo, "add", task_id="R", goal="fees", agent_id="lead", files=["a.py"])
    session = (
        fire(monkeypatch, repo, "claude", "s", "start")["additionalContext"]
        .split()[2]
        .rstrip(".")
    )
    assert not fire(monkeypatch, repo, "claude", "s", "before")
    with pytest.raises(ValueError, match="Scope reserved"):
        execute(repo, "claim", task_id="R", agent_id="codex")
    execute(repo, "claim", task_id="R", agent_id="claude", session=session)
    assert not fire(monkeypatch, repo, "claude", "s", "before")
    assert (
        fire(monkeypatch, repo, "claude", "s", "before", "b.py")["permissionDecision"]
        == "deny"
    )
    assert (
        fire(monkeypatch, repo, "codex", "s", "before")["permissionDecision"] == "deny"
    )
    (repo / "a.py").write_text("change")
    fire(monkeypatch, repo, "claude", "s", "after")
    fire(monkeypatch, repo, "claude", "s", "subagent-stop", agent_id="A")
    fire(monkeypatch, repo, "claude", "s", "end")
    assert execute(repo, "status", task_id="R")["state"] == "active"
    assert execute(repo, "status", task_id="R")["revision"] == 3
    execute(
        repo,
        "handoff",
        task_id="R",
        agent_id="claude",
        revision=3,
        to="codex",
        summary="review",
    )
    assert assist.discover(repo, sender="claude")["task"]["to"] == "codex"
    assert report(repo)["counts"]["team_handoff"] == 1


def test_discovery_and_privacy(repo, monkeypatch):
    setup(repo, ["codex"])
    for key in ["A", "B"]:
        perform(
            repo,
            "start",
            task_id=key,
            goal="Work " + key,
            agent_id="claude",
            decision="private text",
            files=["a.py"],
        )
    assert assist.discover(repo, sender="Claude")["outcome"] == "ambiguous"
    assert assist.discover(repo, sender="other")["outcome"] == "none"
    hit = assist.discover(repo, query="a")
    assert hit["task"]["reported"]["decision"] == "private text"
    assert hit["task"]["notice"]["event"] == "transfer_reads"
    visibility(repo, "silent")
    assert "notice" not in assist.discover(repo, query="A")["task"]
    (repo / "b.py").write_text("other")
    hit = assist.discover(repo, query="Work A")
    assert hit["outcome"] == "review_required" and "reported" not in hit["task"]
    assert hit["task"]["notice"]["priority"] == "warning"
    assert b"private text" not in (repo / ".aictx/activity.sqlite3").read_bytes()
    assert report(repo)["counts"]["transfer_reads"] == 2
    now = automatic.time.time()
    monkeypatch.setattr(automatic.time, "time", lambda: now + 86401)
    assert not report(repo, 1)["counts"]
    assert report(repo, 2)["counts"]


def test_assist_mcp(repo):
    setup(repo, ["codex"])

    def invoke(action, **args):
        req = {
            "method": "tools/call",
            "params": {"name": "aictx_assist", "arguments": {"action": action, **args}},
        }
        res = handle_request(req, repo=str(repo), profile="team")["result"]
        return json.loads(res["content"][0]["text"])

    assert invoke("diagnose")["hooks_on_disk"] == {"codex": True}
    assert invoke("visibility", mode="verbose")["visibility"] == "verbose"
    assert "error" in invoke("activity", days=True)
    assert "error" in invoke("discover", repo="/tmp")
    assert "error" in invoke("setup")
    assert invoke("activity")["visibility"] == "verbose"


def test_process_race(repo):
    setup(repo, list(CONFIG))

    def attempt(i):
        client = list(CONFIG)[i % 3]
        p = subprocess.run(
            [sys.executable, "-m", "aictx", "team", "hook", client, "before"],
            input=json.dumps(event(repo, client, str(i))),
            cwd=repo,
            capture_output=True,
            text=True,
            check=True,
            env=dict(
                os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src")
            ),
        )
        return "deny" in p.stdout

    with ThreadPoolExecutor(8) as pool:
        assert sum(pool.map(attempt, range(8))) == 7
    assert report(repo)["counts"]["reservation_conflicts"] == 7


def test_end_releases_only_session_reservations(repo, monkeypatch):
    setup(repo, ["claude", "codex"])
    fire(monkeypatch, repo, "claude", "one", "before")
    fire(monkeypatch, repo, "claude", "one", "after")
    fire(monkeypatch, repo, "codex", "two", "before", "b.py")
    fire(monkeypatch, repo, "claude", "one", "end")
    assert [r["file"] for r in execute(repo, "status")["reservations"]] == ["b.py"]
    assert assist.discover(repo, sender="claude")["observations"][0]["file"] == "a.py"
    assert not fire(monkeypatch, repo, "codex", "two", "before")


def test_preserve_partial_preexisting_hooks(repo):
    from aictx.team_hooks import entry

    path = repo / CONFIG["claude"]
    path.parent.mkdir()
    original = {"hooks": {"SessionStart": [entry("claude", "SessionStart")]}}
    path.write_text(json.dumps(original))
    setup(repo, ["claude"], shared=True)
    setup(repo, remove=True)
    assert json.loads(path.read_text()) == original


def test_worktree_auto_ownership(repo, monkeypatch):
    def git(*args):
        subprocess.run(
            ["git", "-c", "user.name=test", "-c", "user.email=test@example.com", *args],
            cwd=repo,
            check=True,
            capture_output=True,
        )

    git("add", ".")
    git("commit", "-m", "fixture")
    other = repo.parent / "linked"
    git("worktree", "add", "-b", "other", str(other))
    setup(repo, ["codex"])
    setup(other, ["codex"])
    assert not fire(monkeypatch, repo, "codex", "one", "before")
    assert (
        "integration risk"
        in fire(monkeypatch, other, "codex", "one", "before")["additionalContext"]
    )
    assert (
        fire(monkeypatch, other, "codex", "two", "before")["permissionDecision"]
        == "deny"
    )
    assert not fire(monkeypatch, other, "codex", "one", "before", "b.py")
    assert report(repo)["counts"] == {}


def test_disabled_and_logging_failure(repo, monkeypatch, capsys):
    assert not fire(monkeypatch, repo, "codex", "s", "before")
    assert not (repo / ".aictx").exists()
    setup(repo, ["codex"])
    (repo / ".aictx/activity.sqlite3").mkdir()
    result = perform(repo, "start", task_id="R", goal="work")
    assert result["revision"] == 1
    assert "activity unavailable" in capsys.readouterr().err


def test_stale_pass_and_counts(repo):
    from aictx.transfer import run_check

    setup(repo, ["codex"])
    perform(repo, "start", task_id="R", goal="work", files=["a.py"])
    run_check(repo, "R", 1, "codex", "smoke", [sys.executable, "-c", "pass"])
    assert "verified" in perform(repo, "resume", task_id="R")
    (repo / "b.py").write_text("value=2")
    result = assist.discover(repo, files=["a.py"])
    assert result["outcome"] == "review_required"
    assert "verified" not in result["task"]
    assert report(repo)["counts"]["stale_pass_reads"] == 1


def test_transfer_observer_does_not_bypass_auto(repo, monkeypatch):
    setup(repo, ["codex", "claude"])
    perform(repo, "start", task_id="T", goal="work", files=["a.py"])
    monkeypatch.setenv("AICTX_TASK_ID", "T")
    fire(monkeypatch, repo, "codex", "c", "before")
    assert (
        fire(monkeypatch, repo, "claude", "s", "before")["permissionDecision"] == "deny"
    )
    fire(monkeypatch, repo, "codex", "c", "end")
    assert not fire(monkeypatch, repo, "claude", "s", "before")
    (repo / "a.py").write_text("edited")
    fire(monkeypatch, repo, "claude", "s", "after")
    assert perform(repo, "resume", task_id="T")["recovery"]["edited"] == ["a.py"]


@pytest.mark.parametrize("client", ["claude", "codex"])
def test_worker_handoff(repo, monkeypatch, client):
    setup(repo, [client])

    def worker(agent, phase, path="billing.py"):
        return fire(monkeypatch, repo, client, "parent", phase, path, agent_id=agent)

    assert not worker("A", "before")
    (repo / "billing.py").write_text("amount = 42")
    assert not worker("A", "after")
    assert worker("B", "before")["permissionDecision"] == "deny"
    assert not worker("B", "before", "b.py")
    assert not worker("A", "subagent-stop")
    assert not worker("B", "before")
    assert not worker("A", "subagent-stop")
    assert worker("C", "before", "b.py")["permissionDecision"] == "deny"
    assert worker("C", "before")["permissionDecision"] == "deny"


def test_parent_end_cleans_only_own_family(repo, monkeypatch):
    setup(repo, ["claude", "codex"])
    for client, sid, agent, path in [
        ("claude", "p", "", "parent.py"),
        ("claude", "p", "A", "a.py"),
        ("claude", "p", "B", "b.py"),
        ("claude", "other", "A", "other.py"),
        ("codex", "p", "A", "codex.py"),
    ]:
        assert not fire(monkeypatch, repo, client, sid, "before", path, agent_id=agent)
    fire(monkeypatch, repo, "claude", "p", "end")
    remaining = execute(repo, "status")["reservations"]
    assert {r["file"] for r in remaining} == {"other.py", "codex.py"}


def test_codex_shared_owner_survives_worker_stop(repo, monkeypatch):
    setup(repo, ["codex"])
    assert not fire(monkeypatch, repo, "codex", "p", "before")
    monkeypatch.setattr(sys, "stdin", StringIO(json.dumps(event(repo, "codex", "p"))))
    assert hook("codex", "subagent-stop") == {}
    for fields in ({}, {"agent_id": " "}, {"agent_id": "A"}):
        fire(monkeypatch, repo, "codex", "p", "subagent-stop", **fields)
        assert fire(monkeypatch, repo, "codex", "q", "before")["permissionDecision"] == "deny"
    fire(monkeypatch, repo, "codex", "p", "end")
    assert not fire(monkeypatch, repo, "codex", "q", "before")


@pytest.mark.parametrize("client", ["claude", "codex"])
def test_upgrade_worker_hooks(repo, client, monkeypatch):
    with monkeypatch.context() as legacy:
        legacy.delitem(EVENTS, "SubagentStop")
        setup(repo, [client, "copilot"])
    path = repo / CONFIG[client]
    old = json.loads(path.read_text())
    custom = {"hooks": [{"type": "command", "command": "custom"}]}
    old["hooks"]["SubagentStop"] = [custom]
    path.write_text(json.dumps(old))
    assert not assist.diagnose(repo)["hooks_on_disk"][client]
    setup(repo)
    assert assist.diagnose(repo)["hooks_on_disk"][client]
    assert not setup(repo)["changed"]
    assert "subagentStop" not in json.loads((repo / CONFIG["copilot"]).read_text())["hooks"]
    setup(repo, remove=True)
    assert json.loads(path.read_text()) == {"hooks": {"SubagentStop": [custom]}}
