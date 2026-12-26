"""Measure explicit test selection on a disposable snapshot of this repository."""

import csv
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS = ["tests/test_core.py", "tests/test_decision_guard.py"]


def main():
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(["case", "repeat", "method", "ms", "passed", "failed", "exit"])
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp) / "repo"
        repo.mkdir()
        env = dict(
            os.environ,
            HOME=str(repo.parent / "home"),
            PYTHONPATH=str(repo / "src"),
            PYTHONDONTWRITEBYTECODE="1",
        )
        subprocess.run(
            ["tar", "-x", "-C", repo],
            input=subprocess.check_output(["git", "archive", "HEAD"], cwd=ROOT),
            check=True,
        )
        for args in [
            ["init", "-q", "-b", "main"],
            ["add", "."],
            [
                "-c",
                "user.name=Bench",
                "-c",
                "user.email=bench@example.invalid",
                "commit",
                "-qm",
                "snapshot",
            ],
        ]:
            subprocess.run(["git", *args], cwd=repo, env=env, check=True)
        card = json.loads((repo / ".aictx-decisions/scoped-evidence.json").read_text())
        assert sorted(card["tests"]) == TESTS
        # A maintained note containing the same test mapping. Give the manual
        # baseline perfect selection and charge no time for reading the note.
        (repo / "CONTINUITY.md").write_text(
            card["why"]
            + "\n"
            + ", ".join(card["files"])
            + "\n"
            + ", ".join(card["tests"])
        )
        src = repo / "src/aictx/scope.py"
        original = src.read_text()
        broken = original.replace("if static:", "if False:")
        assert original != broken
        runner = [sys.executable, "-m", "pytest", "-q"]
        selector = [
            sys.executable,
            "-m",
            "aictx",
            "decision",
            "check",
            "--run",
            *runner,
        ]
        rng = random.Random(826)
        for case in ("unrelated", "regression", "restored"):
            src.write_text(
                broken
                if case == "regression"
                else original + "\n"
                if case == "restored"
                else original
            )
            for i in range(3):
                methods = ["manual", "decision"]
                if i == 0:
                    methods.append("suite")
                rng.shuffle(methods)
                for method in methods:
                    if case == "unrelated" and method == "manual":
                        writer.writerow([case, i, method, 0, 0, 0, 0])
                        continue
                    cmd = (
                        selector
                        if method == "decision"
                        else runner + TESTS
                        if method == "manual"
                        else runner
                    )
                    t = time.perf_counter()
                    p = subprocess.run(
                        cmd,
                        cwd=repo,
                        env=env,
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    elapsed = (time.perf_counter() - t) * 1000
                    output = p.stderr + p.stdout
                    counts = {
                        k: int(n)
                        for n, k in re.findall(r"(\d+) (passed|failed)", output)
                    }
                    writer.writerow(
                        [
                            case,
                            i,
                            method,
                            round(elapsed, 2),
                            counts.get("passed", 0),
                            counts.get("failed", 0),
                            p.returncode,
                        ]
                    )
                    sys.stdout.flush()
                    if p.returncode != int(case == "regression") or (
                        "ERROR collecting" in output
                    ):
                        raise RuntimeError(output[-1500:])
                    if case == "regression" and (
                        "test_withdraw_changed_import" not in output
                        or counts.get("failed") != 2
                    ):
                        raise RuntimeError(output[-1500:])
                    if method == "decision" and case == "unrelated":
                        assert json.loads(p.stdout)["ran"] is False
                    elif not counts.get("passed"):
                        raise RuntimeError(output[-1500:])


if __name__ == "__main__":
    main()
