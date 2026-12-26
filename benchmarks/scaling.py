import statistics
import tempfile
import time
from pathlib import Path

from aictx.scaffold import init_transfer_scaffold
from aictx.transfer import perform

with tempfile.TemporaryDirectory() as d:
    r = Path(d)
    init_transfer_scaffold(r, True)
    for i in range(1000):
        perform(r, "start", task_id=str(i), goal="goal " + str(i), summary="a" * 400)
        if i + 1 in (10, 100, 1000):
            times = []
            perform(r, "resume", goal="unrelated")
            for _ in range(51):
                t = time.perf_counter_ns()
                assert perform(r, "resume", goal="unrelated") == {"continuity": False}
                times.append((time.perf_counter_ns() - t) / 1e6)
            print(i + 1, statistics.median(times), flush=True)
