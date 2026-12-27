"""Reject stale package files left by incremental builds."""
import sys
import zipfile
from pathlib import Path

root = Path(__file__).resolve().parents[1] / "src"
expected = {p.relative_to(root).as_posix() for p in (root / "aictx").rglob("*.py")}
with zipfile.ZipFile(sys.argv[1]) as archive:
    actual = {name for name in archive.namelist() if name.startswith("aictx/")}
if expected != actual:
    raise SystemExit(f"Unexpected wheel contents: {sorted(expected ^ actual)}")
print(f"Verified {len(expected)} package files in {Path(sys.argv[1]).stat().st_size} bytes")
