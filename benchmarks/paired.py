"""Paired cold CLI and warm MCP protocol measurements on isolated Git fixtures."""

import argparse
import csv
import gzip
import json
import os
import random
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

BASE = "1e018f19161c194a7d5be150bf79920177b7d4c2"
ROOT = Path(__file__).resolve().parents[1]


def git(repo, *args):
    return subprocess.check_output(["git", "-C", repo, *args])


def trial(src, fixture, interface, profile, i):
    with tempfile.TemporaryDirectory() as d:
        repo = Path(d) / "repo"
        repo.mkdir()
        if fixture == "small":
            file = "parser.py"
            (repo / file).write_text("def parse(value): return int(value)\n")
            (repo / "billing.py").write_text("def vat(value): return 0\n")
            goal = "Handle empty parser input"
        else:
            subprocess.run(
                ["tar", "-x", "-C", repo], input=git(ROOT, "archive", BASE), check=True
            )
            file = "src/aictx/transfer_cli.py"
            goal = "Fix argument parsing in transfer_cli.py"
        git(repo, "init", "-q", "-b", "main")
        git(repo, "add", ".")
        git(
            repo,
            "-c",
            "user.name=Bench",
            "-c",
            "user.email=bench@example.invalid",
            "commit",
            "-qm",
            "fixture",
        )
        env = {
            "PATH": os.environ["PATH"],
            "HOME": str(repo.parent / "home"),
            "PYTHONPATH": str(src),
            "PYTHONHASHSEED": str(i + 1),
            "LANG": "C.UTF-8",
        }
        cmd = [sys.executable, "-m", "aictx"]

        def cli(args):
            return subprocess.check_output(cmd + args, cwd=repo, env=env)

        started = time.perf_counter_ns()
        cli(["init", "--workflow", "transfer", "--yes", "--no-register"] if profile == "full" else ["init"])
        init_ms = (time.perf_counter_ns() - started) / 1e6
        log = {
            "init_ms": init_ms,
            "state_files": sum(p.is_file() for p in (repo / ".aictx").rglob("*")),
            "agents": (repo / "AGENTS.md").read_text(),
            "events": {},
        }
        if interface == "mcp":
            started = time.perf_counter_ns()
            p = subprocess.Popen(
                cmd + ["mcp-server", "--profile", profile],
                cwd=repo,
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
            )

            def send(method, params):
                p.stdin.write(
                    json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "method": method,
                            "params": params,
                            "id": len(log["events"]) + 1,
                        }
                    ).encode()
                    + b"\n"
                )
                p.stdin.flush()
                return p.stdout.readline()

            assert "result" in json.loads(send("initialize", {}))
            p.stdin.write(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
            log["tools"] = json.loads(send("tools/list", {}))["result"]["tools"]

            log["launch_ms"] = (time.perf_counter_ns() - started) / 1e6

        def invoke(stage, action, key, **args):
            argv = ["transfer", action] + ([key] if key else [])
            for k, v in args.items():
                argv += (
                    ["--file", v[0]]
                    if k == "files"
                    else ["--" + k.replace("_", "-"), str(v)]
                )
            params = dict(action=action, task_id=key, **args)
            if not key:
                del params["task_id"]
            tool = "aictx_transfer"
            if profile == "core":
                tool = "aictx_" + {"start": "checkpoint", "finish": "finalize"}.get(
                    action, action
                )
                del params["action"]
                if action == "start":
                    params["revision"] = 0
            start = time.perf_counter_ns()
            raw = (
                cli(argv)
                if interface == "cli"
                else send("tools/call", {"name": tool, "arguments": params})
            )
            duration = (time.perf_counter_ns() - start) / 1e6
            log["events"][stage] = {"ms": duration, "raw": raw.decode()}
            if interface == "cli":
                return json.loads(raw)
            res = json.loads(raw)["result"]
            assert not res["isError"], res
            return json.loads(res["content"][0]["text"])

        first, second = ("claude", "codex") if i % 2 else ("codex", "claude")
        invoke("start", "start", "A", goal=goal, agent_id=first)
        invoke(
            "save",
            "checkpoint",
            "A",
            revision=1,
            agent_id=first,
            status="blocked",
            files=[file],
            summary="Input handling blocked",
            failure="Invalid input",
        )
        a = invoke("resume", "resume", "A")
        invoke(
            "finish",
            "finish",
            "A",
            revision=2,
            agent_id=second,
            status="success",
            summary="Reviewed input",
        )
        invoke("switch", "start", "B", goal="Update VAT on invoices", agent_id=second)
        b = invoke("read_b", "resume", "B")
        log.update(
            recovered=a.get("reported", {}).get("failure") == "Invalid input"
            and file in a.get("files", []),
            isolated=file not in json.dumps(b),
        )
        if profile == "core":
            assert invoke("miss", "resume", None, goal="Unrelated task") == {
                "continuity": False
            }
        if interface == "mcp":
            p.stdin.close()
            assert p.wait(timeout=10) == 0
        return log


def summarize(out):
    import tiktoken

    count = tiktoken.get_encoding("o200k_base").encode_ordinary
    rows = []
    with gzip.open(out / "raw.jsonl.gz", "rt") as f:
        for line in f:
            log = json.loads(line)
            row = {
                k: v for k, v in log.items() if k not in {"events", "agents", "tools"}
            }
            row["instruction_tokens"] = len(count(log["agents"]))
            if "tools" in log:
                row["tools"] = len(log["tools"])
                row["schema_tokens"] = len(
                    count(
                        json.dumps(
                            log["tools"], separators=(",", ":"), ensure_ascii=False
                        )
                    )
                )
            for stage, e in log["events"].items():
                text = e["raw"]
                row[stage + "_ms"] = e["ms"]
                row[stage + "_bytes"] = len(text.encode())
                if log["interface"] == "mcp":
                    text = json.loads(text)["result"]["content"][0]["text"]
                row[stage + "_tokens"] = len(count(text))
            rows.append(row)
    with (out / "trials.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=sorted(set().union(*rows)))
        writer.writeheader()
        writer.writerows(rows)
    for k in sorted({(r["fixture"], r["interface"], r["mode"]) for r in rows}):
        group = [r for r in rows if (r["fixture"], r["interface"], r["mode"]) == k]
        print(
            k,
            len(group),
            {
                m: round(statistics.median(r[m] for r in group), 2)
                for m in (
                    "launch_ms",
                    "init_ms",
                    "state_files",
                    "miss_tokens",
                    "resume_ms",
                    "resume_tokens",
                    "instruction_tokens",
                    "save_tokens",
                    "finish_tokens",
                    "tools",
                    "schema_tokens",
                )
                if m in group[0]
            },
            sum(r["recovered"] and r["isolated"] for r in group),
        )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("--blocks", type=int, default=10)
    parser.add_argument("--candidate", default="HEAD")
    parser.add_argument("--profile", choices=["core"], default="core")
    parser.add_argument("--summarize", action="store_true")
    args = parser.parse_args()
    if args.summarize:
        summarize(args.out)
        return
    args.out.mkdir(exist_ok=True, parents=True)
    seed = 26122026
    rng = random.Random(seed)
    with (
        tempfile.TemporaryDirectory() as tmp,
        gzip.open(args.out / "raw.jsonl.gz", "wt") as f,
    ):
        builds = {
            "base": BASE,
            "branch": git(ROOT, "rev-parse", args.candidate).decode().strip(),
        }
        for name, ref in builds.items():
            dest = Path(tmp) / name
            dest.mkdir()
            subprocess.run(
                ["tar", "-x", "-C", dest], input=git(ROOT, "archive", ref), check=True
            )
        for i in range(-1, args.blocks):
            for fixture in ("small", "project"):
                for interface in ("cli", "mcp"):
                    modes = list(builds)
                    rng.shuffle(modes)
                    for mode in modes:
                        profile = "full" if mode == "base" else args.profile
                        log = trial(
                            Path(tmp) / mode / "src", fixture, interface, profile, i
                        )
                        if i >= 0:
                            f.write(
                                json.dumps(
                                    dict(
                                        log,
                                        mode=mode,
                                        ref=builds[mode],
                                        fixture=fixture,
                                        interface=interface,
                                        block=i,
                                    )
                                )
                                + "\n"
                            )
            print(i, flush=True)


if __name__ == "__main__":
    main()
