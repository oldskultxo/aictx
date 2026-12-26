"""Measure local CLI traffic, or aggregate paired external agent measurements."""

import argparse
import json
import math
import os
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path
from time import perf_counter

VARIANTS = ("native", "markdown", "classic", "transfer")
METRICS = (
    "input_tokens",
    "output_tokens",
    "cost_usd",
    "resume_seconds",
    "repeated_errors",
    "passed",
)


def summarize(rows):
    by_variant = {v: {} for v in VARIANTS}
    for row in rows:
        key = (row["repo"], row["task"], row["model"], row["seed"])
        samples = by_variant[row["variant"]]
        if key in samples:
            raise ValueError(f"Duplicate measurement {key}")
        for field in METRICS:
            value = row[field]
            if (
                not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value < 0
            ):
                raise ValueError(f"Invalid {field}")
        if row["passed"] not in (0, 1):
            raise ValueError("passed must be binary")
        samples[key] = row
    if not by_variant["native"] or any(
        s.keys() != by_variant["native"].keys() for s in by_variant.values()
    ):
        raise ValueError("Expected complete paired trials for all four variants")
    return {
        v: {
            "trials": len(samples),
            **{
                field: statistics.mean(row[field] for row in samples.values())
                for field in METRICS
            },
        }
        for v, samples in by_variant.items()
    }


def trial(root, mode, first, second):
    repo = root / mode
    repo.mkdir()
    env = dict(os.environ, HOME=str(root / ("home-" + mode)))
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    (repo / "parser.py").write_text("def parse(value): return int(value)\n")
    (repo / "billing.py").write_text("def vat(value): return 0\n")
    metrics = {}

    def invoke(phase, *args):
        start = perf_counter()
        p = subprocess.run(
            [sys.executable, "-m", "aictx", *args],
            env=env,
            cwd=repo,
            capture_output=True,
            check=True,
        )
        if phase != "setup":
            metrics[phase] = {
                "stdout_bytes": len(p.stdout),
                "ms": round((perf_counter() - start) * 1000, 1),
            }
            return json.loads(p.stdout)

    invoke("setup", "init", "--workflow", mode, "--yes", "--no-register")
    goal, failure = "Handle empty parser input", "ValueError on empty input"
    if mode == "classic":
        invoke("start", "resume", "--task", goal, "--agent-id", first, "--json")
        invoke(
            "save",
            "finalize",
            "--task",
            goal,
            "--agent-id",
            first,
            "--status",
            "failure",
            "--summary",
            "Parser fails",
            "--error",
            failure,
            "--files-edited",
            "parser.py",
            "--json",
        )
        data = invoke(
            "resume", "resume", "--task", goal, "--agent-id", second, "--json"
        )
        recovered = failure in str(data["capsule"]["failures"])
        other = invoke("switch", "resume", "--task", "Add VAT to billing.py", "--json")
        isolated = "parser.py" not in other["execution_contract"]["edit_scope"][
            "primary"
        ] and (other["capsule"]["first_action"]["path"] != "parser.py")
    else:
        invoke(
            "start", "transfer", "start", "parse", "--goal", goal, "--agent-id", first
        )
        invoke(
            "save",
            "transfer",
            "checkpoint",
            "parse",
            "--revision",
            "1",
            "--agent-id",
            first,
            "--status",
            "blocked",
            "--summary",
            "Parser fails",
            "--failure",
            failure,
            "--file",
            "parser.py",
        )
        data = invoke("resume", "transfer", "resume", "parse")
        recovered = data["reported"]["failure"] == failure and data["agent"] == first
        other = invoke(
            "switch",
            "transfer",
            "start",
            "vat",
            "--goal",
            "Add VAT to billing.py",
            "--agent-id",
            second,
        )
        isolated = "parser.py" not in str(other)
    return {
        "mode": mode,
        "producer": first,
        "consumer": second,
        "recovered": recovered,
        "isolated": isolated,
        "agents_md_bytes": (repo / "AGENTS.md").stat().st_size,
        "phases": metrics,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--measurements", type=Path, help="Paired JSONL from external agent runs"
    )
    args = parser.parse_args()
    if args.measurements:
        rows = [
            json.loads(line)
            for line in args.measurements.read_text().splitlines()
            if line.strip()
        ]
        print(json.dumps(summarize(rows), indent=2))
        return
    results = []
    for first, second in [("claude", "codex"), ("codex", "claude")]:
        with tempfile.TemporaryDirectory() as tmp:
            for mode in ("classic", "transfer"):
                results.append(trial(Path(tmp), mode, first, second))
    print(json.dumps(results, indent=2))
    if not all(row["isolated"] and row["recovered"] for row in results):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
