"""Explain the transfer policy without widening the legacy JSON contract."""

from dataclasses import dataclass, replace
from pathlib import Path

from .csvio import read_csv
from .model import Origin, Record, Report, Scan
from .transfers import (
    FIELDS,
    accepted,
    blank_identifier,
    canonical_count,
    classify,
    exceeds_count_limit,
    grouped,
)

CHECKS = {
    "invalid_quantity": ("qty", "Use a positive count written with digits 0–9 on every leg."),
    "quantity_limit": (
        "qty",
        "These counts agree but exceed the interpreter's integer digit limit. Verify both counts and units.",
    ),
    "leg_count": (
        "leg",
        "Find exactly one outgoing and one incoming leg. Verify missing or extra rows.",
    ),
    "part_mismatch": ("part", "Check both part IDs, including case and leading zeros."),
    "same_location": ("location", "Check the sending and receiving locations."),
    "quantity_mismatch": (
        "qty",
        "Compare the dispatch slip with the physical count. Confirm which entry needs correction.",
    ),
}


def positive(text: str) -> int:
    """Convert a positive ASCII count. Strip padding only for the numeric value."""
    digits = canonical_count(text)
    if not digits:
        raise ValueError("Expected positive ASCII digits.")
    return int(digits)


@dataclass(frozen=True, slots=True)
class _Decision:
    raw: dict[str, str]
    origin: Origin


def _decision(row):
    values = row.raw
    # Only a trusted stored calculation can replace a formula for arithmetic.
    # Keep the original formula and cached observation in the exported row.
    cell = row.cells["qty"]
    if "cached" in cell.details:
        values["qty"] = str(cell.details["cached"])
    return _Decision(values, row.origin)


def explain_transfers(*scans: Scan, packet="") -> Report:
    """Review selected tables together. Their order establishes source order."""
    # When complete, replace per-cell problems with the whole affected group.
    if all(s.complete for s in scans):
        scans = tuple(
            replace(
                s, problems=[p for p in s.problems if p.code not in ("invalid_value", "untrusted_cell")]
            )
            for s in scans
        )
    report = Report("transfers", scans, packet=packet)
    if not report.complete:
        return report
    records: list[Record] = []
    for scan in scans:
        for row in scan.rows:
            movement_cell = row.cells["movement"]
            if movement_cell.state in {"untrusted", "error", "invalid"}:
                # A displayed number is not an identity. Neither coalesce it
                # with trusted text nor let such a group confirm its correction.
                pos = movement_cell.address or f"record {row.origin.record}"
                report.issue(
                    "untrusted_cell",
                    f"{scan.name} · {pos}",
                    "Supply the original movement ID as text before matching this record.",
                    row.ref("unidentified movement", "movement"),
                    identity=("unidentified-movement", scan.name, str(row.origin.record)),
                )
            else:
                records.append(row)
    for movement, group in grouped(records).items():

        def role(r):
            return r.raw["leg"] if r.raw["leg"].strip() else "unspecified"

        def refs(field):
            return [r.ref(role(r), field) for r in group]

        blocked = [
            (r, key)
            for r in group
            for key, c in r.cells.items()
            if c.state in ("untrusted", "error") or (c.state == "invalid" and key != "qty")
        ]
        if blocked:
            report.issue(
                "untrusted_cell",
                movement,
                "Verify the original cell or supply an approved value export.",
                *(r.ref(role(r)) for r in group),
            )
            continue
        legs = [_decision(r) for r in group]
        # An over-limit decimal can still be compared exactly as text. Let
        # the shared classifier determine the first applicable group error.
        code = (
            "invalid_quantity"
            if any(
                r.cells["qty"].state == "invalid" and not exceeds_count_limit(leg.raw["qty"])
                for r, leg in zip(group, legs, strict=True)
            )
            else classify(legs)
        )
        if code == "blank_identifier":
            column = blank_identifier(legs)
            report.issue(code, movement, f"Supply the missing {column}.", *refs(column))
        elif code:
            column, hint = CHECKS[code]
            report.issue(code, movement, hint, *refs(column))
        else:
            report.result(movement, accepted(legs), *(r.ref(r.raw["leg"]) for r in group))
    return report


def inspect_transfers(directory: Path | str, *, packet="", **profile) -> Report:
    scan = read_csv(
        Path(directory) / "transfers.csv", "transfers", FIELDS, converters={"qty": positive}, **profile
    )
    return explain_transfers(scan, packet=packet)
