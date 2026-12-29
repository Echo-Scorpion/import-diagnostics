"""Fictional, read-only transfer comparison. No posting, rounding or unit inference."""

from collections import defaultdict
from datetime import datetime
from pathlib import Path

from .csvio import read_csv
from .model import Report, fits_json_integer
from .transfer_review import positive


def utc(text):
    """The example profile requires UTC at whole-second resolution."""
    if not text.endswith("Z") or len(text) != 20:
        raise ValueError("Use a UTC timestamp like 2027-01-14T10:00:00Z.")
    if datetime.fromisoformat(text).isoformat() != text[:-1] + "+00:00":
        raise ValueError("Use the exact UTC timestamp format.")
    return text


def count(text):
    if not (text.isascii() and text.isdecimal()):
        raise ValueError("Expected a non-negative whole count.")
    return int(text.lstrip("0") or "0")


BALANCE = {"part": str, "lot": str, "location": str, "ea": count}
JOURNAL = {
    "event": str,
    "part": str,
    "lot": str,
    "from": str,
    "to": str,
    "qty": positive,
    "unit": str,
    "at": utc,
}


def _validate(report, scan, cutoff):
    """Return usable rows or None. Never silently retain just one duplicate."""
    if not scan.complete:
        return None
    is_journal = scan.name in ("source", "target")
    groups = defaultdict(list)
    valid = not scan.problems
    rows = []
    for row in scan.rows:
        missing = [k for k, cell in row.cells.items() if not (cell.raw or "").strip()]
        if missing:
            valid = False
            report.issue(
                "required_value", scan.name, "Supply each required field.", row.ref(scan.name, *missing)
            )
        if is_journal:
            key = row.value("event")
            if row.value("unit") != "EA":
                valid = False
                report.issue(
                    "unknown_unit",
                    key,
                    "Supply an EA export or an authorized conversion.",
                    row.ref(scan.name, "part", "unit", "qty"),
                )
            if row.value("from") == row.value("to"):
                valid = False
                report.issue(
                    "same_location",
                    key,
                    "Check both transfer locations.",
                    row.ref(scan.name, "from", "to"),
                )
        else:
            key = _key(row, "location")
        groups[key].append(row)
        if is_journal and row.value("at") and row.value("at") > cutoff:
            report.summary["excluded"].append({"source": scan.name, "record": row.origin.record})
            report.exclude("Event after the inclusive cutoff.", row.ref("later event"))
        else:
            rows.append(row)
    for key, repeated in groups.items():
        if len(repeated) > 1:
            valid = False
            code = "duplicate_event" if is_journal else "duplicate_balance"
            report.issue(
                code,
                str(key),
                "Check all occurrences before replay.",
                *(r.ref(scan.name) for r in repeated),
            )
    if not valid:
        report.withhold(f"{scan.name} has unusable entries")
        return None
    return rows


def _key(row, position):
    return row.value("part"), row.value("lot"), row.value(position)


def _replay(opening, journal, refs, events):
    balances = {_key(r, "location"): r.value("ea") for r in opening}
    for event in sorted(journal, key=lambda r: (r.value("at"), r.value("event"))):
        for field, sign in (("from", -1), ("to", 1)):
            key = _key(event, field)
            balances[key] = balances.get(key, 0) + sign * event.value("qty")
            # Both journals can cite the same event. Keep the two physical
            # references but require a single verified event for correction.
            events[key].add(event.value("event"))
            refs[key].append(
                event.ref(f"{event.source} {field}", "event", "part", "lot", field, "qty", "unit", "at")
            )
    return balances


def _record_total(report, name, balances, *contributors):
    total = sum(balances.values())
    if fits_json_integer(total):
        report.summary[name] = total
        return
    report.withhold(f"{name} exceeds the integer digit limit")
    required = tuple(
        ("balance", *_key(row, "location"))
        if row.source in ("opening", "observed")
        else ("event", row.value("event"))
        for rows in contributors
        for row in rows
    )
    report.issue(
        "quantity_limit",
        name,
        "The total exceeds the integer digit limit. Check the counts and units.",
        *(row.ref(row.source) for rows in contributors for row in rows),
        identity=("total", name),
        required_checks=required,
    )


def _compare_events(report, source, target):
    by_source = {r.value("event"): r for r in source}
    by_target = {r.value("event"): r for r in target}
    visited = set()
    for event in sorted([*source, *target], key=lambda r: (r.value("at"), r.value("event"))):
        key = event.value("event")
        if key in visited:
            continue
        visited.add(key)
        left, right = by_source.get(key), by_target.get(key)
        if not right:
            report.issue(
                "missing_target_event",
                key,
                "Find this event in the target journal.",
                left.ref("source"),
                identity=("event", key),
            )
        elif not left:
            report.issue(
                "unexpected_target_event",
                key,
                "Check the origin of this target event.",
                right.ref("target"),
                identity=("event", key),
            )
        else:
            fields = [f for f in JOURNAL if left.value(f) != right.value(f)]
            if not fields:
                if report.complete:
                    report.confirm(("event", key), left.ref("source"), right.ref("target"))
                continue
            report.issue(
                "event_mismatch",
                key,
                "Compare the two journal entries.",
                left.ref("source", *fields),
                right.ref("target", *fields),
                identity=("event", key),
            )
        if report.summary["first_divergence"] is None:
            report.summary["first_divergence"] = key


def inspect_reconciliation(
    directory: Path | str, *, cutoff: str, observed_complete: bool, packet="", profiles=None
) -> Report:
    """Replay two independent journals against one opening and one observed snapshot."""
    settings = {"cutoff": utc(cutoff), "observed_complete": observed_complete}
    if type(observed_complete) is not bool:
        raise ValueError("Declare whether the closing export is complete.")
    profiles = profiles or {}
    schemas = {"opening": BALANCE, "source": JOURNAL, "target": JOURNAL, "observed": BALANCE}
    if set(profiles) - schemas.keys():
        raise ValueError("Unknown reconciliation input profile.")
    scans = {
        k: read_csv(Path(directory) / (k + ".csv"), k, schema, converters=schema, **profiles.get(k, {}))
        for k, schema in schemas.items()
    }
    report = Report("reconciliation", scans.values(), policy="2", packet=packet, settings=settings)
    summary = report.summary
    summary.update(
        coverage="partial",
        first_divergence=None,
        excluded=[],
        journals="unavailable",
        expected_ea=None,
        replayed_ea=None,
        observed_ea=None,
    )
    if not observed_complete:
        report.withhold("partial observed export")
        report.issue(
            "partial_snapshot", "observed", "Supply a complete closing export to check absent keys."
        )
    opening, source, target, observed = (_validate(report, s, cutoff) for s in scans.values())
    refs = defaultdict(list)
    events = defaultdict(set)
    closing = {}
    totals = {}
    if observed is not None:
        for row in observed:
            key = _key(row, "location")
            closing[key] = row.value("ea")
            refs[key].append(row.ref("observed"))
        if observed_complete:
            totals["observed_ea"] = (closing, observed)
    expected = replay = None
    limited = set()
    if opening is not None and source is not None:
        for row in opening:
            refs[_key(row, "location")].append(row.ref("opening"))
        expected = _replay(opening, source, refs, events)
        totals["expected_ea"] = (expected, opening, source)
        if target is not None:
            replay = _replay(opening, target, refs, events)
            totals["replayed_ea"] = (replay, opening, target)
        for balances in (expected, replay or {}):
            limited.update(key for key, qty in balances.items() if not fits_json_integer(qty))
        if limited:
            report.withhold("A location balance exceeds the integer digit limit")
    for name, inputs in totals.items():
        _record_total(report, name, *inputs)
    # Only confirm individual events after all coverage checks. Withheld
    # totals still permit independent evidence of a journal discrepancy.
    if source is not None and target is not None:
        _compare_events(report, source, target)
        summary["journals"] = "agree" if summary["first_divergence"] is None else "divergent"
    if expected is None:
        return report
    if report.complete:
        summary["coverage"] = "full"
        for name, (_, *contributors) in totals.items():
            if any(contributors):
                report.confirm(
                    ("total", name),
                    *(row.ref(row.source) for rows in contributors for row in rows),
                )
    elif (
        target is None
        and not limited
        and summary["observed_ea"] is not None
        and summary["expected_ea"] is not None
    ):
        summary["coverage"] = "snapshot_only"
    for key in sorted(refs):
        part, lot, location = key
        subject = " / ".join(key)
        required = tuple(("event", event) for event in sorted(events.get(key, ())))
        if key in limited:
            report.issue(
                "quantity_limit",
                subject,
                "The location balance exceeds the integer digit limit. Verify the contributing counts.",
                *refs[key],
                identity=("balance", *key),
                required_checks=required,
            )
            continue
        left = expected.get(key, 0)
        right = replay.get(key, 0) if replay is not None else None
        actual = closing.get(key, 0 if observed is not None and observed_complete else None)
        basis = (
            "recorded"
            if key in closing
            else "absent from complete export"
            if actual == 0
            else "unverified"
        )
        context = {
            "part": part,
            "lot": lot,
            "location": location,
            "expected": left,
            "replayed": right,
            "observed": actual,
            "observed_basis": basis,
        }
        if any(q is not None and q != left for q in (right, actual)):
            report.issue(
                "balance_mismatch",
                subject,
                "Check this part, lot and location independently.",
                *refs[key],
                context=context,
                identity=("balance", *key),
                required_checks=required,
            )
        elif report.complete:
            report.result(subject, context, *refs[key], identity=("balance", *key))
    return report
