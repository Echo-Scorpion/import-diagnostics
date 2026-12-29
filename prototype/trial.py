"""Reproduce the two-consumer import experiment without any project dependencies."""

from pathlib import Path

from review_import import change, supplier

ROOT = Path(__file__).resolve().parent / "examples"
# Expected values are intentionally explicit, independent of the reader.
# An empty list means the selected import checks have no findings.
PACKETS = [
    (change, "late-purchase", []),
    (change, "same-day", []),
    (change, "paths-cancel", []),
    (change, "partial-order", []),
    (change, "duplicate-slot", [("duplicate_slot", "assemblies.csv", [2, 11])]),
    (change, "unknown-part", [("unknown_child", "assemblies.csv", [9])]),
    (change, "clean-change", []),
    (supplier, "moved-promise", []),
    (supplier, "clean-supplier", []),
    (supplier, "no-denominator", []),
    (supplier, "early-clearance", [("before_arrival", "receipts.csv", [2])]),
    (supplier, "two-releases", []),
    (supplier, "duplicate-receipt", [("duplicate_receipt", "receipts.csv", [2, 3])]),
]


def main() -> int:
    failures = total = flagged = 0
    for consumer, name, expected in PACKETS:
        folder = ROOT / name
        total += len(list(folder.glob("*.csv")))
        issues = consumer(folder)
        actual = [
            (issue.code, issue.sources[0].file, [s.record for s in issue.sources])
            for issue in issues
        ]
        if actual != expected:
            failures += 1
            print(f"FAIL {name} expected {expected}, found {actual}")
        else:
            print(f"PASS {consumer.__name__:8} {name:18} {actual or 'clear'}")
        flagged += bool(issues)
    print(
        f"{len(PACKETS) - failures}/{len(PACKETS)} packets matched. "
        f"{total} CSV files. {flagged} packets with findings."
    )
    return int(failures != 0)


if __name__ == "__main__":
    raise SystemExit(main())
