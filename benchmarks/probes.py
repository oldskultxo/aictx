"""Integrity probes. Run separately from the timed benchmark."""

import json
import os
import subprocess as sp
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

root = Path(sys.argv[1]).resolve()
out = Path(sys.argv[2])
out.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(root / "src"))
with tempfile.TemporaryDirectory() as home:
    os.environ["HOME"] = home
    from aictx.scaffold import init_transfer_scaffold
    from aictx.transfer import perform, run_check

    rows = []
    for case in (
        "no_change",
        "scoped_edit",
        "scoped_deletion",
        "unlisted_dependency",
        "unrelated_commit",
        "branch_change",
        "failed_check",
        "claim_only",
        "concurrent_update",
        "interrupted_check",
    ):
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)

            def git(*args, repo=repo):
                sp.run(
                    [
                        "git",
                        "-C",
                        repo,
                        "-c",
                        "user.name=Bench",
                        "-c",
                        "user.email=bench@example.invalid",
                        *args,
                    ],
                    check=True,
                    capture_output=True,
                )

            git("init", "-q", "-b", "main")
            init_transfer_scaffold(repo, update_gitignore=True)
            (repo / "parser.py").write_text(
                "from config import DEFAULT\ndef parse(value): return int(value or DEFAULT)\n"
            )
            (repo / "config.py").write_text("DEFAULT=0\n")
            (repo / "test_parser.py").write_text(
                'from parser import parse\nassert parse("") == 0\n'
            )
            git("add", "parser.py", "config.py", "test_parser.py")
            git("commit", "-qm", "Initial")

            def task(action, repo=repo, **kwargs):
                return perform(repo, action, task_id="A", **kwargs)

            task(
                "start",
                goal="Verify empty input",
                files=["parser.py", "test_parser.py"],
                decision="Keep zero fallback",
            )
            cmd = [sys.executable, "-B", "test_parser.py"]
            row = {"case": case}
            if case == "claim_only":
                task("finish", revision=1, status="success", summary="All tests passed")
            elif case == "concurrent_update":

                def race(i):
                    try:
                        task(
                            "checkpoint",
                            revision=1,
                            agent_id=str(i),
                            summary="writer " + str(i),
                        )
                        return "accepted"
                    except ValueError as e:
                        return str(e)

                with ThreadPoolExecutor(8) as pool:
                    row["writers"] = list(pool.map(race, range(8)))
            elif case == "interrupted_check":
                # Simulate an interrupted lifecycle via a failed launch.
                try:
                    run_check(
                        repo, "A", 1, "runner", "missing", [str(repo / "missing")]
                    )
                except FileNotFoundError:
                    row["launch_failed"] = True
            else:
                if case == "failed_check":
                    cmd = [sys.executable, "-c", "raise SystemExit(3)"]
                row["receipt"] = run_check(repo, "A", 1, "runner", "check", cmd)
            if case == "scoped_edit":
                (repo / "parser.py").write_text("def parse(value): return 1\n")
            if case == "scoped_deletion":
                (repo / "parser.py").unlink()
            if case == "unlisted_dependency":
                (repo / "config.py").write_text("DEFAULT=1\n")
            if case == "unrelated_commit":
                (repo / "README.md").write_text("Unrelated change")
                git("add", "README.md")
                git("commit", "-qm", "Update docs")
            if case == "branch_change":
                git("switch", "-c", "other")
            result = task("resume")
            row.update(
                resume=result,
                zero_evidence_visible="verified" in result,
                drift="inferred" in result,
                independent_test_exit=sp.run(
                    [sys.executable, "-B", "test_parser.py"],
                    cwd=repo,
                    capture_output=True,
                    check=False,
                ).returncode,
            )
            rows.append(row)
    (out / "probes.json").write_text(json.dumps(rows, indent=2))
    for r in rows:
        print(
            r["case"],
            r["zero_evidence_visible"],
            r["drift"],
            r["independent_test_exit"],
        )
