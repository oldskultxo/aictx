import json
import os
import re
import shlex
import subprocess
import sys
import xml.etree.ElementTree as ET
from html import unescape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"


def test_public_collision_demo(tmp_path):
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    demo = readme.split("## Try a collision")[1].split("## What changes")[0]
    commands = re.findall(r"```sh\n(.*?)\n```", demo, re.DOTALL)
    site = unescape((DOCS / "index.html").read_text(encoding="utf-8"))
    env = {k: v for k, v in os.environ.items() if not k.startswith(("AICTX_", "GIT_"))}
    env["PYTHONPATH"] = str(ROOT / "src")
    assert len(commands) == 2
    for block in commands:
        assert block in site
        for line in block.splitlines():
            args = shlex.split(line)
            if args == ["git", "init", "-q"]:
                subprocess.run(args, cwd=tmp_path, env=env, check=True)
                continue
            assert args[:2] == ["aictx", "team"]
            result = subprocess.run(
                [sys.executable, "-m", *args],
                cwd=tmp_path,
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            if args[2:4] == ["claim", "R8"]:
                assert result.returncode == 2
                assert result.stderr.strip() in site and result.stderr.strip() in demo
                assert (
                    json.loads(result.stderr)["error"]
                    == "Scope reserved by claude on R7"
                )
            else:
                assert result.returncode == 0, result.stderr
    task = json.loads(result.stdout)
    assert task["owner"] == "codex" and task["reported"]["decision"] == "Round per line"


def test_public_routes():
    locations = {
        node.text for node in ET.parse(DOCS / "sitemap.xml").iterfind(".//{*}loc")
    }
    expected = {"https://aictx.org/" + p.stem + ".html" for p in DOCS.glob("*.md")}
    assert locations == expected | {"https://aictx.org/"}
    assert ET.parse(DOCS / "images/agent-team.svg").getroot().tag.endswith("}svg")
    aliases = set()
    for path in [DOCS / "index.html", *DOCS.glob("*.md")]:
        header = path.read_text(encoding="utf-8").split("---\n", 2)[1]
        for alias in re.findall(r"^  - (/\S+)$", header, re.MULTILINE):
            assert alias not in aliases and "https://aictx.org" + alias not in locations
            aliases.add(alias)
    assert {
        "/QUICK-START.html",
        "/USER_MANUAL.html",
        "/TECHNICAL_DOCUMENTATION.html",
    } <= aliases


def test_quickstart(tmp_path):
    guide = (DOCS / "QUICKSTART.md").read_text(encoding="utf-8")
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    install, demo = re.findall(r"```sh\n(.*?)\n```", guide, re.DOTALL)
    assert install in readme and demo in readme
    assert '/QUICKSTART.html' in (DOCS / "index.html").read_text()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("AICTX_", "GIT_"))}
    env["PYTHONPATH"] = str(ROOT / "src")
    lines = demo.splitlines()
    assert lines[:3] == ["mkdir refund-demo", "cd refund-demo", "git init -q"]
    repo = tmp_path / "refund-demo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, env=env, check=True)
    results = {}
    for line in lines[3:]:
        args = shlex.split(line)
        assert args[0] == "aictx"
        results[args[1]] = json.loads(subprocess.check_output(
            [sys.executable, "-m", *args], cwd=repo, env=env, text=True
        ))
    assert results["diagnose"]["hooks_on_disk"] == {"codex": True}
    hit = results["discover"]
    assert hit["outcome"] == "found" and hit["task"]["id"] == "R7"
    assert hit["task"]["reported"]["decision"] == "Round per line"


def test_handoff_measurements():
    rows = subprocess.check_output(
        [sys.executable, ROOT / "benchmarks/handoffs.py"], text=True
    )
    assert rows == (ROOT / "benchmarks/results/handoffs.csv").read_text()
