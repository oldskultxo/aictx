"""Measure local CLI traffic, or aggregate paired external agent measurements."""

import math
import statistics

VARIANTS = ("native", "transfer")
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
        raise ValueError("Expected complete paired trials for both variants")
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
