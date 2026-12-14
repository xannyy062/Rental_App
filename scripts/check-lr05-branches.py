"""Enforce the branch-only threshold in a Coverage.py JSON report."""

import argparse
import json
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    report = json.loads(args.report.read_text(encoding="utf-8"))
    covered = report["totals"]["covered_branches"]
    total = report["totals"]["num_branches"]
    if not total:
        print("No branch coverage recorded")
        return 2
    print(f"Branches: {covered}/{total} ({100 * covered / total:.2f}%), minimum 70%")
    return int(100 * covered < 70 * total)


if __name__ == "__main__":
    raise SystemExit(main())
