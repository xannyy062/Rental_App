"""Reject untracked Must rules and broken evidence links."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MATRIX = ROOT / "docs" / "traceability.md"
RECOVERY_TEST = "../tests/test_v1_lifecycle_recovery.py"


def main() -> int:
    missing = []
    observed = set()
    for line in MATRIX.read_text(encoding="utf-8").splitlines():
        columns = [cell.strip() for cell in line.split("|")[1:-1]]
        if len(columns) != 8 or columns[2] != "Must":
            continue
        requirement, evidence, status = columns[0], columns[6], columns[7]
        observed.add(requirement)
        links = re.findall(r"\]\(([^)#]+)", evidence)
        if not links or not all((MATRIX.parent / link).is_file() for link in links):
            missing.append(f"{requirement}: missing or broken evidence")
        incomplete = RECOVERY_TEST not in links or status.startswith("Частично")
        if requirement == "NFR-06" and incomplete:
            missing.append("NFR-06: missing scheduler recovery evidence")
        if not any(link.startswith("../tests/") for link in links):
            missing.append(f"{requirement}: no executable evidence linked")
    if len(observed) < 8 or "NFR-06" not in observed:
        missing.append("The Must matrix is incomplete")
    for item in missing:
        print(item)
    print(f"{len(observed)} Must rows checked for executable evidence")
    return int(bool(missing))


if __name__ == "__main__":
    raise SystemExit(main())
