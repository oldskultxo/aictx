"""Run a three-branch switch using fresh MCP/CLI processes, without any AI accounts."""

import csv
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV = {k: v for k, v in os.environ.items() if not k.startswith(("AICTX_", "GIT_"))}
ENV["PYTHONPATH"] = str(ROOT / "src")


def run(tree, *cmd, payload=None):
    return subprocess.run(
        cmd,
        cwd=tree,
        env=ENV,
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
        input=json.dumps(payload) + "\n" if payload else None,
    ).stdout


def cli(tree, *args, payload=None):
    return json.loads(
        run(tree, sys.executable, "-m", "aictx", *args, payload=payload) or "{}"
    )


def rpc(tree, agent, name="aictx_assist", **args):
    response = cli(
        tree,
        "mcp-server",
        "--profile",
        "team",
        "--agent-id",
        agent,
        payload={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": args},
        },
    )["result"]
    if response["isError"]:
        raise RuntimeError(response)
    return json.loads(response["content"][0]["text"])


def hook(tree, agent, phase):
    event = {"session_id": agent + "-session", "cwd": str(tree)}
    if agent == "claude":
        event.update(
            tool_name="Write", tool_input={"file_path": str(tree / "billing.py")}
        )
    else:
        event.update(
            tool_name="apply_patch",
            tool_input={
                "command": "*** Begin Patch\n*** Update File: billing.py\n*** End Patch"
            },
        )
    return cli(tree, "team", "hook", agent, phase, payload=event).get(
        "hookSpecificOutput", {}
    )


def scenario(base, first, second):
    a, b, c = [base / n for n in ("billing", "payments", "audit")]
    a.mkdir()
    run(a, "git", "init", "-q", "-b", "billing")
    (a / "billing.py").write_text("import rates\n")
    (a / "rates.py").write_text("rate=1\n")
    run(a, "git", "add", ".")
    run(
        a,
        "git",
        "-c",
        "user.name=Demo",
        "-c",
        "user.email=demo@example.invalid",
        "commit",
        "-qm",
        "fixture",
    )

    def start(tree):
        if tree != a:
            run(a, "git", "worktree", "add", "-q", "-b", tree.name, str(tree))
        cli(tree, "setup", "--client", "claude", "--client", "codex")

    start(a)
    start(b)
    assert not hook(a, first, "before")
    (a / "billing.py").write_text("import rates\n# round per line\n")
    hook(a, first, "after")
    rpc(
        a,
        first,
        "aictx_checkpoint",
        task_id="R7",
        revision=0,
        files=["billing.py"],
        goal="Refunds",
        decision="Round per line",
        next_action="Check discounts",
    )
    rpc(
        a,
        first,
        action="share",
        task_id="R7",
        note="Use the local rate fixture",
        files=["rates.py"],
    )
    assert hook(a, second, "before")["permissionDecision"] == "deny"
    assert "integration risk" in hook(b, second, "before")["additionalContext"]
    (b / "billing.py").write_text("# payments\n")
    # No final handoff, SessionEnd or post-edit event in B.
    start(c)
    assert rpc(c, first, action="discover")["outcome"] == "none"
    sessions = rpc(c, first, action="overview")["sessions"]
    assert len(sessions) == 2
    partial = rpc(b, first, action="discover", sender=second)
    assert partial["outcome"] == "partial" and partial["observations"][0]["pending"]
    hit = rpc(a, second, action="discover", sender=first)
    assert hit["task"]["reported"]["decision"] == "Round per line"
    assert hit["task"]["reported"]["next_action"] == "Check discounts"
    cli(a, "release-session", hit["observations"][0]["session"], "--reviewed")
    assert "integration risk" in hook(a, second, "before")["additionalContext"]
    rpc(a, second, "aictx_checkpoint", task_id="R7", revision=1, summary="Resumed")
    assert rpc(a, first, action="discover", sender=second)["task"]["revision"] == 2
    fresh = rpc(c, first, action="recall", files=["rates.py"])["findings"][0]
    assert fresh["reported"] == "Use the local rate fixture"
    (c / "rates.py").write_text("rate=2\n")
    stale = rpc(c, first, action="recall", files=["rates.py"])["findings"][0]
    assert "reported" not in stale and stale["status"] == "review_required"
    assert (b / "billing.py").read_text() == "# payments\n"
    yield first, second, hit["outcome"], partial["outcome"], fresh["status"], stale[
        "status"
    ]


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with assertions enabled")
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(
        [
            "from",
            "to",
            "checkpoint",
            "missing_post_edit",
            "shared_note",
            "changed_inputs",
        ]
    )
    for pair in [("claude", "codex"), ("codex", "claude")]:
        with tempfile.TemporaryDirectory() as tmp:
            writer.writerows(scenario(Path(tmp).resolve(), *pair))
