"""Run with PYTHONPATH pointing at aictx/src. Changes cross-file inputs, then reads actual AICTX evidence."""

import csv
import subprocess
import sys
import tempfile
from pathlib import Path

from aictx.scaffold import init_transfer_scaffold
from aictx.transfer import perform, run_check

examples = [
    (
        "python",
        "transitive",
        "entry.py",
        "import dep",
        "dep.py",
        "import target",
        "target.py",
    ),
    (
        "python",
        "package",
        "entry.py",
        "from pkg import target",
        "",
        "",
        "pkg/target.py",
    ),
    (
        "python",
        "dynamic",
        "entry.py",
        'from importlib import import_module\nmodule=import_module("target")',
        "",
        "",
        "target.py",
    ),
    (
        "typescript",
        "relative",
        "entry.ts",
        'import {value} from "./target.js"',
        "",
        "",
        "target.ts",
    ),
    (
        "typescript",
        "barrel",
        "entry.ts",
        'import {value} from "./lib"',
        "lib/index.ts",
        'export * from "../target"',
        "target.ts",
    ),
    (
        "typescript",
        "alias",
        "entry.ts",
        'import {value} from "@/target"',
        "",
        "",
        "src/target.ts",
    ),
    ("ruby", "relative", "entry.rb", 'require_relative "target"', "", "", "target.rb"),
    (
        "ruby",
        "transitive",
        "entry.rb",
        'require_relative "dep"',
        "dep.rb",
        'require_relative "target"',
        "target.rb",
    ),
    ("ruby", "load-path", "entry.rb", 'require "target"', "", "", "lib/target.rb"),
    (
        "java",
        "qualified",
        "Entry.java",
        "import service.Target;",
        "",
        "",
        "src/main/java/service/Target.java",
    ),
    (
        "java",
        "static",
        "Entry.java",
        "import static service.Target.value;",
        "",
        "",
        "src/main/java/service/Target.java",
    ),
    (
        "java",
        "same-package",
        "Entry.java",
        "package service; class Entry {Target t;}",
        "",
        "",
        "Target.java",
    ),
]

rows = []
for lang, case, src, s, dep, b, tar in examples:
    for explicit in [False, True]:
        with tempfile.TemporaryDirectory() as d:
            r = Path(d)
            init_transfer_scaffold(r, True)
            for name, content in [
                (src, s),
                (dep, b),
                (tar, "# v1" if lang == "python" else "v1"),
            ]:
                if name:
                    (r / name).parent.mkdir(exist_ok=True, parents=True)
                    (r / name).write_text(content)
            perform(
                r,
                "start",
                task_id="a",
                goal="check contract",
                files=[src, tar] if explicit else [src],
            )
            cmd = [
                sys.executable,
                "-c",
                f'from pathlib import Path;assert Path("{tar}").read_text().endswith("v1")',
            ]
            run_check(r, "a", 1, "runner", "input-v1", cmd)
            assert "verified" in perform(r, "resume", task_id="a")
            (r / tar).write_text("# v2" if lang == "python" else "v2")
            assert (
                subprocess.run(cmd, cwd=r, capture_output=True, check=False).returncode
                != 0
            )
            rows.append(
                [
                    lang,
                    case,
                    explicit,
                    "verified" not in perform(r, "resume", task_id="a"),
                ]
            )
writer = csv.writer(sys.stdout, lineterminator="\n")
writer.writerow(["language", "case", "explicit_dependency", "withdrew_zero_exit"])
writer.writerows(rows)
