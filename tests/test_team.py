import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from aictx import team
from aictx.scaffold import init_transfer_scaffold
from aictx.team import execute
from aictx.team_hooks import CONFIG, configure, configured
from aictx.transfer import perform

CLI = [sys.executable, "-m", "aictx"]


def git(repo, *args):
    subprocess.run(
        ["git", "-c", "user.name=test", "-c", "user.email=test@example.invalid", *args],
        cwd=repo,
        check=True,
        capture_output=True,
    )


@pytest.fixture
def repo(tmp_path, monkeypatch):
    for k in os.environ.copy():
        if k.startswith("AICTX_TEAM_"):
            monkeypatch.delenv(k)
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).resolve().parents[1] / "src"))
    root = tmp_path / "project"
    root.mkdir()
    git(root, "init", "-b", "main")
    (root / "a.py").write_text("import b")
    (root / "b.py").write_text("value=1")
    git(root, "add", ".")
    git(root, "commit", "-m", "first")
    return root


def add(repo, key="A", file="a.py", **opts):
    return execute(
        repo, "add", task_id=key, agent_id="lead", goal="fix", files=[file], **opts
    )


def test_process_race(repo):
    add(repo)
    workers = [
        subprocess.Popen(
            [*CLI, "team", "claim", "A", "--agent-id", f"worker{i}"],
            cwd=repo,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        for i in range(8)
    ]
    replies = [p.communicate(timeout=30) for p in workers]
    assert sorted(p.returncode for p in workers) == [0] + [2] * 7
    assert sum(b"unavailable" in err for _, err in replies) == 7
    assert execute(repo, "status", task_id="A")["revision"] == 2


def test_worktrees(repo):
    linked = repo.parent / "linked"
    git(repo, "worktree", "add", "-b", "second", str(linked))
    add(repo, to="claude")
    add(repo, "B", "a.py")
    add(repo, "C", "new.py")
    assert execute(repo, "claim", agent_id="claude")["id"] == "A"
    assert execute(linked, "claim", task_id="C", agent_id="copilot")["id"] == "C"
    with pytest.raises(ValueError, match="reserved"):
        execute(repo, "claim", task_id="B", agent_id="codex")
    with pytest.raises(ValueError, match="lease"):
        execute(linked, "checkpoint", task_id="A", agent_id="claude", revision=2)
    (repo / "b.py").write_text("value=2")
    execute(
        repo,
        "handoff",
        task_id="A",
        agent_id="claude",
        revision=2,
        to="codex",
        summary="review",
        decision="keep two",
    )
    assert execute(linked, "status", task_id="A")["review_required"] == ["b.py"]
    with pytest.raises(ValueError, match="Review"):
        execute(linked, "claim", task_id="A", agent_id="codex")
    (linked / "b.py").write_text("value=2")
    data = execute(linked, "claim", task_id="A", agent_id="codex")
    assert data["reported"]["decision"] == "keep two" and "verified" not in data
    with pytest.raises(ValueError, match="Revision"):
        execute(
            linked, "finish", task_id="A", agent_id="codex", revision=3, summary="done"
        )
    execute(linked, "finish", task_id="A", agent_id="codex", revision=4, summary="done")
    assert execute(repo, "claim", agent_id="lead") == {"available": False}
    assert execute(repo, "status", task_id="B")["review_required"] == ["b.py"]
    assert (
        execute(repo, "claim", task_id="B", revision=1, reviewed=True, agent_id="lead")[
            "id"
        ]
        == "B"
    )


def test_recover(repo, monkeypatch):
    add(repo, decision="old")
    execute(repo, "claim", agent_id="first")
    add(repo, "B")
    now = team.time.time()
    monkeypatch.setattr(team.time, "time", lambda: now + team.LEASE + 1)
    assert execute(repo, "claim", agent_id="second") == {"available": False}
    assert "reported" not in execute(repo, "status", task_id="A")
    with pytest.raises(ValueError, match="reserved"):
        execute(repo, "claim", task_id="B", agent_id="second")
    result = execute(
        repo, "claim", task_id="A", revision=2, agent_id="second", reviewed=True
    )
    assert result["review_interruption"] and "reported" not in result
    assert (
        execute(repo, "history", task_id="A", revision=1)["historical"][0]["reported"][
            "decision"
        ]
        == "old"
    )
    with pytest.raises(ValueError, match="lease"):
        execute(repo, "checkpoint", task_id="A", agent_id="first", revision=3)


@pytest.mark.parametrize("client", list(CONFIG))
def test_hooks(repo, client):
    path = repo / CONFIG[client]
    path.parent.mkdir(parents=True, exist_ok=True)
    previous = {"version": 1, "hooks": {"custom": []}}
    path.write_text(json.dumps(previous))
    assert configure(repo, client, False)["changed"]
    assert configured(repo, client)
    assert not configure(repo, client, False)["changed"]
    add(repo)
    execute(repo, "claim", agent_id=client)
    env = dict(
        os.environ,
        AICTX_TEAM_CLIENT=client,
        AICTX_TEAM_TASK="A",
        AICTX_TEAM_AGENT=client,
        AICTX_TEAM_ROOT=str(repo),
    )

    def event(phase, name):
        if client == "codex":
            data = {
                "tool_name": "apply_patch",
                "tool_input": {
                    "command": f"*** Begin Patch\n*** Update File: {name}\n*** End Patch"
                },
            }
        elif client == "claude":
            data = {"tool_name": "Write", "tool_input": {"file_path": str(repo / name)}}
        else:
            data = {"toolName": "edit", "toolArgs": json.dumps({"path": name})}
        out = subprocess.check_output(
            [*CLI, "team", "hook", client, phase],
            cwd=repo,
            env=env,
            input=json.dumps(data),
            text=True,
        )
        result = json.loads(out or "{}")
        return result.get("hookSpecificOutput", result)

    assert "AICTX team" in event("start", "a.py")["additionalContext"]
    assert event("before", "b.py")["permissionDecision"] == "deny"
    assert event("before", "a.py") == {}
    (repo / "a.py").write_text("updated")
    event("after", "a.py")
    event("after", "a.py")
    data = execute(repo, "status", task_id="A")
    assert data["revision"] == 3 and data["unreviewed_edits"] == ["a.py"]
    assert configure(repo, client, True)["changed"]
    assert json.loads(path.read_text()) == previous


def test_import_transfer(repo):
    init_transfer_scaffold(repo, True)
    perform(repo, "start", task_id="solo", goal="fix", files=["a.py"], decision="keep")
    subprocess.run(
        [*CLI, "team", "add", "A", "--agent-id", "lead", "--from-transfer", "solo"],
        cwd=repo,
        check=True,
    )
    assert execute(repo, "claim", agent_id="claude")["reported"]["decision"] == "keep"


def test_stdio_relay(repo):
    add(repo, to="claude")
    for actor, recipient in [
        ("claude", "codex"),
        ("codex", "copilot"),
        ("copilot", None),
    ]:
        with subprocess.Popen(
            [*CLI, "mcp-server", "--profile", "team", "--agent-id", actor],
            cwd=repo,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        ) as server:

            def send(method, params, server=server):
                server.stdin.write(
                    json.dumps(
                        {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
                    )
                    + "\n"
                )
                server.stdin.flush()
                return json.loads(server.stdout.readline())["result"]

            def invoke(action, send=send, **opts):
                res = send(
                    "tools/call",
                    {"name": "aictx_team", "arguments": {"action": action, **opts}},
                )
                assert not res["isError"], res
                return json.loads(res["content"][0]["text"])

            assert send("initialize", {})["capabilities"] == {"tools": {}}
            assert len(send("tools/list", {})["tools"]) == 7
            job = invoke("claim")
            assert job["owner"] == actor
            if actor != "claude":
                assert job["reported"]["decision"] == "per line"
            opts = {"task_id": "A", "revision": job["revision"], "summary": "ok"}
            if recipient:
                invoke("handoff", to=recipient, decision="per line", **opts)
            else:
                invoke("finish", **opts)
            server.stdin.close()
            assert server.wait(timeout=10) == 0
    assert execute(repo, "status", task_id="A")["state"] == "done"


@pytest.mark.skipif(os.name == "nt", reason="POSIX launcher fixture")
@pytest.mark.parametrize("client", list(CONFIG))
def test_local_launch(repo, client, monkeypatch):
    folder = repo.parent / "bin"
    folder.mkdir()
    monkeypatch.setenv("PATH", str(folder) + os.pathsep + os.environ["PATH"])
    for name, body in {
        "aictx": 'exec "' + sys.executable + '" -m aictx "$@"',
        client: """set -eu
test "$1" = "--example"
test "$AICTX_TEAM_TASK" = A
test "$AICTX_TEAM_AGENT" = "$AICTX_TEAM_CLIENT"
test -z "${AICTX_TASK_ID:-}"
echo '{}' | aictx team hook "$AICTX_TEAM_CLIENT" start
aictx team checkpoint --revision 2 --summary testing
exit 9""",
    }.items():
        script = folder / name
        script.write_text("#!/bin/sh\n" + body + "\n")
        script.chmod(0o700)
    monkeypatch.setenv("AICTX_TASK_ID", "unrelated")
    add(repo, to=client)
    configure(repo, client, False)
    result = subprocess.run(
        [*CLI, "team", "run", client, "--example"],
        check=False,
        cwd=repo,
        capture_output=True,
    )
    assert result.returncode == 9, result.stderr
    assert b"additionalContext" in result.stdout
    job = execute(repo, "status", task_id="A")
    assert job["state"] == "active" and job["revision"] == 3
