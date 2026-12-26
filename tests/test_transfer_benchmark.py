import runpy
from pathlib import Path

import pytest

MODULE = runpy.run_path(
    str(Path(__file__).resolve().parents[1] / "benchmarks/continuity.py")
)


def test_measurements_must_be_paired():
    rows = [
        {
            "repo": "r",
            "task": "t",
            "model": "m",
            "seed": 1,
            "variant": v,
            "input_tokens": 1,
            "output_tokens": 2,
            "cost_usd": 0.1,
            "resume_seconds": 3,
            "repeated_errors": 0,
            "passed": 1,
        }
        for v in MODULE["VARIANTS"]
    ]
    report = MODULE["summarize"](rows)
    assert report["transfer"]["cost_usd"] == 0.1
    for invalid in [rows[:-1], rows + rows, [*rows[:-1], dict(rows[-1], cost_usd=-1)]]:
        with pytest.raises(ValueError):
            MODULE["summarize"](invalid)
