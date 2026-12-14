"""Check durable assertions with five controlled, isolated pricing mutants."""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODULE = Path("rental_app/bookings/domain/pricing.py")
MUTATIONS = (
    ("checkout counted", "rate * period.nights", "rate * (period.nights + 1)"),
    ("fixed month divisor", "// month_days", "// 30"),
    ("next month day mispriced", "month_days - cursor.day + 1", "month_days - cursor.day + 2"),
    ("wrong daily tariff", '"daily": daily_price', '"daily": monthly_price'),
    ("accept zero after rounding", ".rounded().require_positive()", ".rounded()"),
)
TESTS = ["tests/test_booking_domain.py", "tests/test_booking_pricing.py"]


def run(source: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:randomly", "-q", *TESTS],
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": str(source), "PYTHONDONTWRITEBYTECODE": "1"},
        text=True,
        capture_output=True,
        timeout=30,
        check=False,
    )


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="lr05-mutation-") as directory:
        source = Path(directory) / "src"
        shutil.copytree(
            ROOT / "src" / "rental_app",
            source / "rental_app",
            ignore=shutil.ignore_patterns("__pycache__"),
        )
        baseline = run(source)
        if baseline.returncode:
            print(baseline.stdout, baseline.stderr)
            return 2
        path = source / MODULE
        original = path.read_text(encoding="utf-8")
        killed = 0
        for label, before, after in MUTATIONS:
            if original.count(before) != 1:
                raise ValueError(f"{label}: expected exactly one matching statement")
            path.write_text(original.replace(before, after), encoding="utf-8")
            result = run(source)
            if result.returncode == 0:
                print(f"SURVIVED {label}")
                continue
            failed = [line for line in result.stdout.splitlines() if line.startswith("FAILED ")]
            if result.returncode != 1 or not failed:
                print(result.stdout, result.stderr)
                return 2
            killed += 1
            print(f"KILLED {label}: {failed[0].removeprefix('FAILED ')}")
    score = 100 * killed / len(MUTATIONS)
    print(f"{killed}/{len(MUTATIONS)} selected mutants killed ({score:.0f}%)")
    return int(score < 70)


if __name__ == "__main__":
    raise SystemExit(main())
