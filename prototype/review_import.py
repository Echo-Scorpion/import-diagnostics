"""Two example importers. These rules belong to the applications."""

import argparse
import json
from dataclasses import asdict, replace
from datetime import date
from pathlib import Path

from table_evidence import Issue, read_table


def identifier(text: str) -> str:
    if not text.strip():
        raise ValueError("A nonblank identifier is required.")
    return text


def count(text: str) -> int:
    if not (text.isascii() and text.isdecimal()):
        raise ValueError("Supply a whole count using digits 0 through 9.")
    return int(text)


def positive(text: str) -> int:
    value = count(text)
    if value == 0:
        raise ValueError("Supply at least one unit.")
    return value


def day(text: str) -> date:
    value = date.fromisoformat(text)
    if value.isoformat() != text:
        raise ValueError("Use YYYY-MM-DD.")
    return value


def optional_day(text: str) -> date | None:
    return None if text == "" else day(text)


def packet(folder, tables):
    rows, issues = {}, []
    for name, schema, key, duplicate_code in tables:
        table = read_table(folder / (name + ".csv"), schema, unique=key)
        for issue in table.issues:
            if issue.code == "duplicate_key":
                issue = replace(issue, code=duplicate_code)
            issues.append(issue)
        rows[name] = table.rows
    return rows, issues


CHANGE = [
    (
        "stock",
        {"part": identifier, "on_hand": count, "held": count},
        ("part",),
        "duplicate_part",
    ),
    (
        "assemblies",
        {"parent": identifier, "slot": identifier, "child": identifier, "qty": positive},
        ("parent", "slot"),
        "duplicate_slot",
    ),
    (
        "jobs",
        {
            "job_id": identifier,
            "need": day,
            "qty": positive,
            "before": identifier,
            "after": identifier,
        },
        ("job_id",),
        "duplicate_job",
    ),
    (
        "receipts",
        {"line_id": identifier, "part": identifier, "qty": positive, "usable": day},
        ("line_id",),
        "duplicate_line",
    ),
]


def change(folder: Path) -> list[Issue]:
    tables, issues = packet(folder, CHANGE)
    if issues:
        return issues
    known = {row.data["part"] for row in tables["stock"]}
    known.update(row.data["parent"] for row in tables["assemblies"])
    for row in tables["assemblies"]:
        if row.data["child"] not in known:
            issues.append(
                Issue(
                    "unknown_child",
                    ("child",),
                    (row.origin,),
                    "Child has no stock or assembly definition.",
                )
            )
    return issues


SUPPLIER = [
    (
        "lines",
        {"line": identifier, "ordered": day, "qty": positive, "state": identifier},
        ("line",),
        "duplicate_line",
    ),
    ("promises", {"line": identifier, "confirmed": day, "due": day}, (), None),
    (
        "receipts",
        {
            "receipt": identifier,
            "line": identifier,
            "qty": positive,
            "arrived": day,
            "usable": optional_day,
        },
        ("receipt",),
        "duplicate_receipt",
    ),
]


def supplier(folder: Path) -> list[Issue]:
    tables, issues = packet(folder, SUPPLIER)
    if issues:
        return issues
    for row in tables["receipts"]:
        cleared = row.data["usable"]
        if cleared is not None and cleared < row.data["arrived"]:
            issues.append(
                Issue(
                    "before_arrival",
                    ("usable", "arrived"),
                    (row.origin,),
                    "Clearance predates physical arrival.",
                )
            )
    return issues


def main() -> int:
    parsers = {"change": change, "supplier": supplier}
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("schema", choices=parsers)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    try:
        issues = parsers[args.schema](args.directory)
    except (OSError, UnicodeError) as exc:
        parser.error(str(exc))
    print(json.dumps({"check": args.schema, "issues": [asdict(i) for i in issues]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
