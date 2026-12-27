"""Race independent local CLI tasks for one file in disposable Git repositories."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path


def race(repo, count=8):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("AICTX_", "GIT_"))}
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
    cli = [sys.executable, "-m", "aictx", "team"]
    subprocess.run(["git", "init", "-q"], cwd=repo, env=env, check=True)
    (repo / "billing.py").touch()
    ids = [f"R{i}" for i in range(count)]
    for key in ids:
        subprocess.run(
            [
                *cli,
                "add",
                key,
                "--agent-id",
                "lead",
                "--goal",
                "Review",
                "--file",
                "billing.py",
            ],
            cwd=repo,
            env=env,
            stdout=subprocess.DEVNULL,
            check=True,
        )
    workers = []
    try:
        for key in ids:
            workers.append(
                subprocess.Popen(
                    [*cli, "claim", key, "--agent-id", f"worker-{key}"],
                    cwd=repo,
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
            )
        replies = [p.communicate(timeout=30) for p in workers]
    finally:
        for p in workers:
            if p.poll() is None:
                p.kill()
                p.wait()
    winners = [
        json.loads(out) for (out, _), p in zip(replies, workers) if p.returncode == 0
    ]
    if len(winners) != 1 or winners[0]["state"] != "active":
        raise RuntimeError(replies)
    winner = winners[0]
    reason = f"Scope reserved by {winner['owner']} on {winner['id']}"
    denied = sum(
        p.returncode == 2 and json.loads(err)["error"] == reason
        for (_, err), p in zip(replies, workers)
    )
    if denied != count - 1:
        raise RuntimeError(replies)
    return len(winners), denied


if __name__ == "__main__":
    print("round,claims,accepted,conflicts")
    for run in range(1, 4):
        with tempfile.TemporaryDirectory() as tmp:
            accepted, conflicts = race(Path(tmp))
            print(f"{run},{accepted + conflicts},{accepted},{conflicts}")
