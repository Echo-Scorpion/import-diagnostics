"""Inventory transfer policy. No file I/O or stock posting."""

import sys
from collections.abc import Iterable, Mapping, Sequence
from typing import Protocol

FIELDS = ("movement", "leg", "part", "location", "qty", "label")


class Position(Protocol):
    record: int
    start: int
    end: int


class Leg(Protocol):
    raw: Mapping[str, str]
    origin: Position


def canonical_count(text: str) -> str | None:
    """Keep the original text in its cell. Compare only significant ASCII digits."""
    if text.isascii() and text.isdecimal():
        return text.lstrip("0") or None
    return None


def exceeds_count_limit(text: str) -> bool:
    """A valid decimal can still be too long for the host's integer conversion."""
    if len(text) <= sys.int_info.str_digits_check_threshold:
        return False
    limit = sys.get_int_max_str_digits()
    digits = canonical_count(text)
    return bool(limit and digits and len(digits) > limit)


def group_error(size: int, invalid_count: bool) -> str | None:
    """The two highest-priority checks can be made without retaining a group."""
    if invalid_count:
        return "invalid_quantity"
    return "leg_count" if size != 2 else None


def blank_identifier(group):
    return next(
        (key for key in ("movement", "part", "location") if any(not r.raw[key].strip() for r in group)),
        None,
    )


def classify(group: Sequence[Leg]) -> str | None:
    """The first applicable rule wins, including for three or more legs."""
    error = group_error(len(group), any(canonical_count(r.raw["qty"]) is None for r in group))
    if error:
        return error
    if {r.raw["leg"] for r in group} != {"out", "in"}:
        return "leg_count"
    if blank_identifier(group):
        return "blank_identifier"
    a, b = (r.raw for r in group)
    if a["part"] != b["part"]:
        return "part_mismatch"
    if a["location"] == b["location"]:
        return "same_location"
    if canonical_count(a["qty"]) != canonical_count(b["qty"]):
        return "quantity_mismatch"
    if exceeds_count_limit(a["qty"]):
        return "quantity_limit"
    return None


def accepted(group: Sequence[Leg]) -> dict:
    out, incoming = group if group[0].raw["leg"] == "out" else reversed(group)
    return {
        "movement": out.raw["movement"],
        "part": out.raw["part"],
        "source": out.raw["location"],
        "destination": incoming.raw["location"],
        "qty": int(out.raw["qty"].lstrip("0")),
        "records": [out.origin.record, incoming.origin.record],
    }


def coordinates(row: Leg) -> dict:
    pos = row.origin
    return {"record": pos.record, "start": pos.start, "end": pos.end}


def grouped(rows: Iterable[Leg]) -> dict[str, list[Leg]]:
    groups = {}
    for row in rows:
        groups.setdefault(row.raw["movement"], []).append(row)
    return groups


def review_transfers(rows: Iterable[Leg]) -> dict:
    """Group a complete table in file order and return the compact JSON contract."""
    valid, issues = [], []
    for movement, group in grouped(rows).items():
        code = classify(group)
        if code:
            issues.append(
                {"movement": movement, "code": code, "rows": [coordinates(row) for row in group]}
            )
        else:
            valid.append(accepted(group))
    return {"status": "review" if issues else "ok", "accepted": valid, "issues": issues}
