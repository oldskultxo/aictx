"""Probe the discovery contract across fresh stdio processes, without model calls."""

import csv
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path


def measure():
    env = {k: v for k, v in os.environ.items() if not k.startswith(("AICTX_", "GIT_"))}
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(["case", "outcome", "decision_returned", "check_returned"])

    with tempfile.TemporaryDirectory() as repo:
        def run(*args, request=None):
            return subprocess.run(
                args, cwd=repo, env=env, input=request, capture_output=True,
                text=True, check=True, timeout=20,
            ).stdout

        def cli(*args, request=None):
            return run(sys.executable, "-m", "aictx", *args, request=request)

        def call(agent, name, **args):
            request = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": name, "arguments": args}}
            response = cli("mcp-server", "--profile", "team", "--agent-id", agent,
                           request=json.dumps(request) + "\n")
            result = json.loads(response)["result"]
            if result["isError"]:
                raise RuntimeError(result)
            return json.loads(result["content"][0]["text"])

        decision = "Round each line"
        def save(task):
            call("claude", "aictx_checkpoint", task_id=task, revision=0,
                 goal="Refund " + task, files=["billing.py"], decision=decision)

        def probe(case, expected, reported=False, checked=False):
            data = call("codex", "aictx_assist", action="discover", sender="claude")
            task = data.get("task", {})
            observed = (data["outcome"], decision in json.dumps(data), "verified" in task)
            if observed != (expected, reported, checked):
                raise RuntimeError((case, data))
            if reported and task["reported"]["decision"] != decision:
                raise RuntimeError(data)
            if checked and task["verified"]["process_exited_zero"] != "rate":
                raise RuntimeError(data)
            writer.writerow([case, *observed])

        run("git", "init", "-q")
        cli("init")
        (Path(repo) / "billing.py").write_text("import rates\n")
        rates = Path(repo) / "rates.py"
        rates.write_text("rate = 1\n")
        probe("empty", "none")
        save("R7")
        probe("report_only", "found", True)
        cli("transfer", "check", "R7", "--agent-id", "claude", "--revision", "1", "--label", "rate",
            "--", sys.executable, "-c", "import billing; assert billing.rates.rate == 1")
        probe("passing", "found", True, True)
        rates.write_text("rate = 22\n")
        probe("import_changed", "review_required")
        save("R8")
        probe("two_open", "ambiguous")


if __name__ == "__main__":
    measure()
