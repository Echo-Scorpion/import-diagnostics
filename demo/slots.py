"""A separate engineering caller using only the public evidence API."""

import argparse
import json
from collections import defaultdict
from pathlib import Path

from import_diagnostics import Report, read_csv


def count(value):
    if not (value.isascii() and value.isdecimal() and int(value) > 0):
        raise ValueError("Expected positive whole pieces")
    return int(value)


def inspect_slots(folder):
    """Check slot identity and whether a child is defined. No allocation or expansion."""
    folder = Path(folder)
    stock = read_csv(folder / "stock.csv", "stock", ("part", "on_hand", "held"))
    assemblies = read_csv(
        folder / "assemblies.csv",
        "assemblies",
        ("parent", "slot", "child", "qty"),
        converters={"qty": count},
    )
    review = Report("engineering-slots", [stock, assemblies])
    if not review.complete:
        return review

    definitions = defaultdict(list)
    occurrences = defaultdict(list)
    for row in stock.rows:
        if row.raw["part"].strip():
            definitions[row.raw["part"]].append(row.ref("stock", "part"))
        else:
            review.issue("missing_part", "stock", "Supply a part ID.", row.ref("stock", "part"))
    for row in assemblies.rows:
        parent = row.raw["parent"]
        occurrences[parent, row.raw["slot"]].append(row)
        if parent.strip():
            definitions[parent].append(row.ref("assembly", "parent"))
    for (parent, slot), group in occurrences.items():
        label = f"{parent} / {slot}"
        key = ("slot", parent, slot)
        if len(group) > 1:
            review.issue(
                "duplicate_slot",
                label,
                "Check each occurrence before building the assembly.",
                *(r.ref("occurrence", "parent", "slot", "child") for r in group),
                identity=key,
            )
            continue
        (row,) = group
        missing = [name for name, raw in row.raw.items() if not raw.strip()]
        if missing:
            review.issue(
                "missing_field",
                label,
                "Complete this position.",
                row.ref("slot", *missing),
                identity=key,
            )
            continue
        if row.cells["qty"].state == "invalid":
            continue  # The reader has already identified this count.
        child = row.raw["child"]
        if child not in definitions:
            review.issue(
                "unknown_child",
                label,
                "Find a matching stock or assembly definition.",
                row.ref("slot", "child"),
                identity=key,
            )
        else:
            review.result(
                label,
                {"child": child, "pieces": row.value("qty")},
                row.ref("slot"),
                *definitions[child],
                identity=key,
            )
    return review


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    report = inspect_slots(parser.parse_args().folder)
    print(json.dumps(report.to_dict(), indent=2))
    raise SystemExit(0 if report.complete else 2)
