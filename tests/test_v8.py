import json
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from aictx import __version__
from aictx.entrypoint import main
from aictx.mcp.server import handle_request
from aictx.transfer import perform
from aictx.team_hooks import hook


def test_version_and_integrations():
    root = Path(__file__).resolve().parents[1]
    assert (
        __version__
        == tomllib.loads((root / "pyproject.toml").read_text())["project"]["version"]
    )
    manifests = list(root.glob("integrations/*/plugins/aictx/.*-plugin/plugin.json"))
    assert len(manifests) == 2
    for path in manifests:
        assert json.loads(path.read_text())["version"] == __version__


def test_init_preserves_private_data(tmp_path):
    args = ["init", "--repo", str(tmp_path)]
    main(args)
    marker = tmp_path / ".aictx/state.json"
    marker.write_text('{"local":true}')
    perform(tmp_path, "start", task_id="A", goal="test")
    main(args)
    assert marker.read_text() == '{"local":true}'
    assert perform(tmp_path, "resume", task_id="A")["revision"] == 1
    assert (tmp_path / ".gitignore").read_text() == "/.aictx/\n"
    assert not (tmp_path / "AGENTS.md").exists()


def test_linked_ignore(tmp_path):
    target = tmp_path / "custom"
    target.touch()
    (tmp_path / ".gitignore").symlink_to(target)
    with pytest.raises(SystemExit):
        main(["init", "--repo", str(tmp_path)])
    assert not target.read_text()


def test_core_stdio(tmp_path):
    requests = [
        ("initialize", {}),
        ("ping", {}),
        ("tools/list", {}),
        ("tools/call", {"name": "aictx_team", "arguments": {"action": "status"}}),
        (
            "tools/call",
            {
                "name": "aictx_checkpoint",
                "arguments": {"task_id": "A", "revision": 0, "goal": "test"},
            },
        ),
        ("tools/call", {"name": "aictx_resume", "arguments": {"task_id": "A"}}),
    ]
    main(["init", "--repo", str(tmp_path)])
    messages = "".join(
        json.dumps(dict(jsonrpc="2.0", id=i, method=m, params=p)) + "\n"
        for i, (m, p) in enumerate(requests)
    )
    out = subprocess.check_output(
        [sys.executable, "-m", "aictx", "mcp-server", "--repo", str(tmp_path)],
        input=messages,
        text=True,
    )
    results = [json.loads(line)["result"] for line in out.splitlines()]
    assert results[1] == {} and len(results[2]["tools"]) == 5
    assert results[3]["isError"] and not results[4]["isError"]
    assert json.loads(results[5]["content"][0]["text"])["goal"] == "test"
    assert (
        handle_request({"method": "missing"}, repo=str(tmp_path), profile="core")[
            "error"
        ]["code"]
        == -32601
    )


def test_transfer_hook(tmp_path, monkeypatch):
    from io import StringIO

    monkeypatch.chdir(tmp_path)
    subprocess.run(["git", "init", "-q"], check=True)
    main(["init"])
    perform(tmp_path, "start", task_id="A", goal="test")
    monkeypatch.setenv("AICTX_TASK_ID", "A")
    monkeypatch.delenv("AICTX_TEAM_TASK", raising=False)

    def event(phase, path):
        monkeypatch.setattr(
            sys,
            "stdin",
            StringIO(
                json.dumps({"tool_name": "Write", "tool_input": {"file_path": path}})
            ),
        )
        return hook("claude", phase)

    assert "additionalContext" in event("start", "a")["hookSpecificOutput"]
    assert (
        event("before", ".aictx/transfers.sqlite3")["hookSpecificOutput"][
            "permissionDecision"
        ]
        == "deny"
    )
    (tmp_path / "a").touch()
    event("after", "a")
    assert perform(tmp_path, "resume", task_id="A")["recovery"]["edited"] == ["a"]
