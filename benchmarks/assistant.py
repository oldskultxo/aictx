"""Measure fresh hook processes with synthetic client events and no model access."""

import csv
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def measure():
    root = Path(__file__).resolve().parents[1]
    env = {k: v for k, v in os.environ.items() if not k.startswith(("AICTX_", "GIT_"))}
    env["PYTHONPATH"] = str(root / "src")
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(["round", "phase", "elapsed_ms", "stdout_bytes"])
    with tempfile.TemporaryDirectory() as temp:
        repo = Path(temp).resolve()
        subprocess.run(["git", "init", "-q"], cwd=repo, env=env, check=True)

        def run(*args, event=None):
            return subprocess.run(
                [sys.executable, "-m", "aictx", *args],
                cwd=repo,
                env=env,
                input=json.dumps(event).encode(),
                capture_output=True,
                check=True,
            ).stdout

        run("setup", "--client", "codex", "--client", "claude")
        hook = ("team", "hook")
        for i in range(10):
            path = repo / f"f{i}.py"
            event = {
                "session_id": str(i),
                "tool_name": "Write",
                "tool_input": {"file_path": str(path)},
            }
            other = {
                "session_id": str(i),
                "tool_name": "apply_patch",
                "tool_input": {
                    "command": f"*** Begin Patch\n*** Update File: {path.name}\n*** End Patch"
                },
            }
            for phase in ("start", "before", "after", "conflict", "end"):
                if phase == "after":
                    path.write_text("pass")
                start = time.perf_counter()
                if phase == "conflict":
                    out = run(*hook, "codex", "before", event=other)
                else:
                    out = run(*hook, "claude", phase, event=event)
                elapsed = (time.perf_counter() - start) * 1000
                if phase == "conflict":
                    assert (
                        json.loads(out)["hookSpecificOutput"]["permissionDecision"]
                        == "deny"
                    )
                else:
                    assert not out
                writer.writerow([i + 1, phase, round(elapsed, 2), len(out)])
        counts = json.loads(run("activity"))["counts"]
        assert counts["file_observations"] == counts["reservation_conflicts"] == 10
        assert not json.loads(run("team", "status"))["reservations"]


if __name__ == "__main__":
    measure()
