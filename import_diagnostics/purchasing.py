"""Fictional purchasing policy. Never join receipt quantities to promise rows."""

from collections import defaultdict
from datetime import date
from pathlib import Path

from .csvio import read_csv
from .model import Report, Scan, fits_json_integer
from .transfer_review import positive


def iso_date(text: str) -> str:
    if date.fromisoformat(text).isoformat() != text:
        raise ValueError("Expected YYYY-MM-DD.")
    return text


TABLES = {
    "lines": {"line": str, "ordered": iso_date, "qty": positive, "state": str},
    "receipts": {"receipt": str, "line": str, "qty": positive, "arrived": iso_date, "usable": iso_date},
    "promises": {"line": str, "confirmed": iso_date, "due": iso_date},
}


def inspect_purchases(directory: Path | str, *, as_of=None, packet="", profiles=None) -> Report:
    """Read each role independently so mappings and encodings can differ."""
    profiles = profiles or {}
    if set(profiles) - TABLES.keys():
        raise ValueError("Unknown purchasing input profile.")
    tables = [
        read_csv(
            Path(directory) / f"{role}.csv", role, schema, converters=schema, **profiles.get(role, {})
        )
        for role, schema in TABLES.items()
    ]
    return review_purchases(*tables, as_of=as_of, packet=packet)


def review_purchases(lines: Scan, receipts: Scan, promises: Scan, *, as_of=None, packet="") -> Report:
    """A receipt is physical on arrival. Usability requires a documented date."""
    if as_of is not None:
        as_of = iso_date(as_of)
    report = Report(
        "purchasing", [lines, receipts, promises], policy="2", packet=packet, settings={"as_of": as_of}
    )
    if not report.complete:
        return report

    orders, deliveries, confirmations = (defaultdict(list) for _ in range(3))
    receipt_ids, confirmed_dates = defaultdict(list), defaultdict(list)
    blocked = set()
    for table, bucket in ((lines, orders), (receipts, deliveries), (promises, confirmations)):
        for row in table.rows:
            key = row.raw["line"]
            bucket[key].append(row)
            if table is receipts:
                receipt_ids[row.raw["receipt"]].append(row)
            if table is promises:
                confirmed_dates[key, row.value("confirmed")].append(row)
            for field, cell in row.cells.items():
                if cell.state == "invalid":
                    blocked.add(key)  # The reader already cites this cell.
                elif cell.state != "value" or not str(cell.value).strip():
                    if cell.state == "blank" and table is receipts and field == "usable":
                        continue
                    blocked.add(key)
                    report.issue(
                        "required_value", key, f"Supply a valid {field}.", row.ref(table.name, field)
                    )

    for key, rows in orders.items():
        if len(rows) > 1:
            blocked.add(key)
            report.issue(
                "duplicate_line",
                key,
                "Check every order carrying this line ID.",
                *(r.ref("order", "line") for r in rows),
                identity=("line", key),
            )
    for identity, rows in receipt_ids.items():
        if identity and len(rows) > 1:
            blocked.update(r.raw["line"] for r in rows)
            report.issue(
                "duplicate_receipt",
                identity,
                "Resolve the repeated receipt ID before totaling either order.",
                *(r.ref("receipt", "receipt", "line", "qty") for r in rows),
                identity=("receipt", identity),
            )
    for (key, confirmed), rows in confirmed_dates.items():
        if confirmed and len({r.value("due") for r in rows}) > 1:
            blocked.add(key)
            report.issue(
                "conflicting_confirmation",
                key,
                "Check the due dates confirmed on the same day.",
                *(r.ref("confirmation") for r in rows),
                identity=("confirmation-date", key, confirmed),
                required_checks=(("confirmation-count", key, confirmed, str(len(rows))),),
            )
    for table in (receipts, promises):
        for row in table.rows:
            key = row.raw["line"]
            if key.strip() and key not in orders:
                report.issue(
                    "unknown_line",
                    key,
                    "Check the line ID against the order export.",
                    row.ref(table.name, "line"),
                )
            if table is receipts:
                arrived, usable = row.value("arrived"), row.value("usable")
                if arrived and usable and usable < arrived:
                    blocked.add(key)
                    report.issue(
                        "before_arrival",
                        key,
                        "Clearance cannot precede arrival.",
                        row.ref("receipt", "arrived", "usable"),
                        identity=("receipt-dates", key, row.raw["receipt"]),
                    )

    for key, group in orders.items():
        if key in blocked:
            report.exclude(
                "Related findings prevent totaling this order line.",
                *(r.ref("order") for r in group),
                *(r.ref("receipt") for r in deliveries[key]),
                *(r.ref("confirmation") for r in confirmations[key]),
            )
            continue
        (order,) = group
        if order.value("state") != "active" or (as_of and order.value("ordered") > as_of):
            if confirmations[key]:
                report.exclude(
                    "The order is outside the selected active orders.",
                    *(r.ref("confirmation") for r in confirmations[key]),
                )
        if order.value("state") != "active":
            report.issue(
                "order_state",
                key,
                "Only active orders can be totaled in this example.",
                order.ref("order", "state"),
                *(r.ref("receipt") for r in deliveries[key]),
                identity=("line", key),
            )
            continue
        if as_of and order.value("ordered") > as_of:
            report.issue(
                "later_order",
                key,
                "This order falls after the selected date.",
                order.ref("order", "ordered"),
                *(r.ref("receipt") for r in deliveries[key]),
                identity=("line", key),
            )
            continue
        current, cleared, refs = [], [], [order.ref("order")]
        for row in deliveries[key]:
            later = as_of is not None and row.value("arrived") > as_of
            refs.append(row.ref("later receipt" if later else "receipt"))
            if later:
                report.exclude("Receipt after the selected cutoff.", row.ref("later receipt"))
                continue
            current.append(row)
            # Assignment can be established independently of whether the
            # order total passes. Moving the receipt cannot verify this link.
            report.confirm(
                ("assigned-receipt", row.raw["receipt"], key),
                order.ref("order", "line"),
                row.ref("receipt", "receipt", "line", "qty", "arrived"),
            )
            usable = row.value("usable")
            if usable and (not as_of or usable <= as_of):
                cleared.append(row)
        ordered = order.value("qty")
        received = sum(r.value("qty") for r in current)
        if received > ordered:
            if confirmations[key]:
                report.exclude(
                    "Confirmation history does not contribute to the receipt total.",
                    *(r.ref("confirmation") for r in confirmations[key]),
                )
            message = "Compare the order with each physical receipt."
            if not fits_json_integer(received):
                # The inequality has already been proved with exact arithmetic.
                # An oversized total must not prevent exporting the witnesses.
                message += " The receipt total exceeds the integer digit limit."
                received = None
            report.issue(
                "over_receipt",
                key,
                message,
                order.ref("order", "line", "qty"),
                *(r.ref("receipt", "receipt", "line", "arrived", "qty") for r in current),
                context={"ordered": ordered, "received": received},
                identity=("line", key),
                required_checks=tuple(("assigned-receipt", r.raw["receipt"], key) for r in current),
            )
            continue
        for receipt in current:
            if receipt.value("usable"):
                report.confirm(
                    ("receipt-dates", key, receipt.raw["receipt"]),
                    receipt.ref("receipt", "receipt", "line", "arrived", "usable"),
                )
        ready = sum(r.value("qty") for r in cleared)
        unknown = sum(r.value("qty") for r in current if r.cells["usable"].state == "blank")
        checked_dates = set()
        for row in confirmations[key]:
            later = as_of and row.value("confirmed") > as_of
            refs.append(row.ref("later confirmation" if later else "confirmation"))
            if later:
                report.exclude("Confirmation after the selected cutoff.", row.ref("later confirmation"))
            elif row.value("confirmed") not in checked_dates:
                confirmed = row.value("confirmed")
                checked_dates.add(confirmed)
                observations = confirmed_dates[key, confirmed]
                report.confirm(
                    ("confirmation-date", key, confirmed),
                    *(item.ref("confirmation") for item in observations),
                )
                # A single observation cannot establish consistency for a
                # previously disputed set. Each additional confirming row
                # witnesses a lower bound, independent of file order.
                for count, item in enumerate(observations[1:], 2):
                    report.confirm(
                        ("confirmation-count", key, confirmed, str(count)),
                        item.ref("confirmation"),
                    )
        report.result(
            key,
            {
                "ordered": ordered,
                "received": received,
                "cleared": ready,
                "pending": received - ready,
                "clearance_unknown": unknown,
                "outstanding": ordered - received,
                "fully_usable_on": max(r.value("usable") for r in cleared) if ready == ordered else None,
            },
            *refs,
            identity=("line", key),
        )
    return report
