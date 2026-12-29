"""Optional XLSX reader. Inspect formula and cached views of the same bytes."""

from contextlib import ExitStack
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from .csvio import header_names
from .model import Cell, Origin, Problem, Record, Scan, convert
from .transfer_review import explain_transfers, positive
from .transfers import FIELDS

# The worksheet XML may be tiny even when a distant cell would cause
# openpyxl to allocate millions of empty cells in both in-memory views.
MAX_REVIEW_CELLS = 250_000


def _scalar(value):
    if value is None or type(value) in (str, float, int, bool):
        return value
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if hasattr(value, "text"):  # array formulas
        return value.text
    return str(value)


def _merged(sheet, row, column):
    return next(
        (
            r
            for r in sheet.merged_cells.ranges
            if r.min_row <= row <= r.max_row and r.min_col <= column <= r.max_col
        ),
        None,
    )


def _observation(cell, cached, merged, field, converter, text_only, formula):
    original = _scalar(cell.value)
    raw = None if original is None else str(original)
    details = {"type": cell.data_type, "number_format": cell.number_format}
    attrs = {"address": cell.coordinate, "details": details}
    if merged:
        details["merged"] = str(merged)
        return Cell(raw, None, "untrusted", **attrs)
    if cell.data_type == "e":
        return Cell(raw, None, "error", **attrs)
    if cell.data_type == "f":
        value = _scalar(cached.value)
        details.update(cached=value, freshness="unknown")
        if formula != "cached" or value is None or cached.data_type == "e" or text_only:
            return Cell(raw, None, "untrusted", **attrs)
        return replace(convert(str(value), converter, **attrs), raw=raw)
    if text_only and original is not None and cell.data_type not in {"s", "inlineStr"}:
        return Cell(raw, None, "untrusted", **attrs)
    return convert(raw, converter, **attrs)


def _read_sheet(scan, sheet, cached, fields, names, converters, text_fields, positions):
    from openpyxl.utils.cell import column_index_from_string

    header = scan.profile["header_row"]
    scan.profile.update(merged=sorted(map(str, sheet.merged_cells.ranges)), visibility=sheet.sheet_state)
    if header > sheet.max_row:
        return scan.fail("header", "The selected header is outside the worksheet.", record=header)
    width = sheet.max_column if positions is None else len(fields)
    if (sheet.max_row - header + 1) * width > MAX_REVIEW_CELLS:
        return scan.fail("workbook_size", "Check for distant cells or review a smaller export.")
    if positions is None:
        labels = [cell.value for cell in sheet[header]]
        if len([v for v in labels if v is not None]) != len(names) or any(
            labels.count(s) != 1 for s in names
        ):
            return scan.fail(
                "header", "Select a row with unique headers or map exact column letters.", record=header
            )
        indexes = {k: labels.index(label) + 1 for k, label in zip(fields, names)}
        for column, label in enumerate(labels, start=1):
            if label is not None:
                continue
            for number in range(header + 1, sheet.max_row + 1):
                other = sheet.cell(number, column)
                if other.value is not None:
                    return scan.fail(
                        "header",
                        "A populated column has no header. Name it or map positions explicitly.",
                        record=number,
                        address=other.coordinate,
                    )
    else:
        indexes = {k: column_index_from_string(positions[k]) for k in fields}
        if len(set(indexes.values())) != len(fields) or max(indexes.values()) > sheet.max_column:
            return scan.fail(
                "header",
                "Column positions must be distinct and inside the selected sheet.",
                record=header,
            )
    headers = {}
    for key, column in indexes.items():
        item = sheet.cell(header, column)
        span = _merged(sheet, header, column)
        if span and positions is None:
            return scan.fail(
                "header", "Map the merged header explicitly.", record=header, address=item.coordinate
            )
        anchor = span.start_cell if span else item
        if anchor.value is None or anchor.data_type in ("f", "e"):
            return scan.fail(
                "header", "Supply a literal header.", record=header, address=item.coordinate
            )
        headers[key] = {"address": item.coordinate, "text": _scalar(anchor.value)}
        if span:
            headers[key].update(anchor=anchor.coordinate, merged=str(span))
    scan.profile["headers"] = headers
    scan.profile["records_read"] = sheet.max_row - header
    for number in range(header + 1, sheet.max_row + 1):
        cells = {}
        for key, column in indexes.items():
            cell = _observation(
                sheet.cell(number, column),
                cached.cell(number, column),
                _merged(sheet, number, column),
                key,
                converters.get(key),
                key in text_fields,
                scan.profile["formula"],
            )
            if cell.state in {"invalid", "error", "untrusted"}:
                scan.problems.append(
                    Problem(
                        "invalid_value" if cell.state == "invalid" else "untrusted_cell",
                        f"Check {key} in the workbook.",
                        record=number,
                        field=key,
                        address=cell.address,
                    )
                )
            cells[key] = cell
        scan.rows.append(Record(scan.name, Origin(number), cells))
    return scan.finish()


def _read_tables(
    path,
    roles,
    fields,
    *,
    header_row=1,
    columns=None,
    positions=None,
    converters=None,
    text_fields=(),
    formula="reject",
):
    path = Path(path)
    fields = tuple(fields)
    names = header_names(fields, columns)
    converters = converters or {}
    text_fields = set(text_fields)
    if set(converters) - set(fields) or text_fields - set(fields):
        raise ValueError("Declare all converted and text-only fields.")
    if formula not in ("reject", "cached") or type(header_row) is not int or header_row < 1:
        raise ValueError("Choose reject or cached and supply a positive header row.")
    if positions is not None and (columns is not None or set(positions) != set(fields)):
        raise ValueError("Map either header names or a column letter for every field.")
    if not roles or any(not s for s in roles.values()):
        raise ValueError("Select at least one named sheet.")
    tables = [
        Scan(
            role,
            path.name,
            "xlsx",
            {
                "sheet": sheet,
                "header_row": header_row,
                "columns": dict(zip(fields, names)) if positions is None else None,
                "positions": dict(positions) if positions is not None else None,
                "formula": formula,
                "text_fields": sorted(text_fields),
            },
        )
        for role, sheet in roles.items()
    ]
    first = tables[0]
    raw = first.load(path)
    if raw is None:
        for item in tables[1:]:
            item.state, item.problems = first.state, first.problems.copy()
        return tables
    for item in tables:
        item.digest = first.digest
    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        raise RuntimeError("Workbook support requires the xlsx extra (openpyxl).") from exc
    with ExitStack() as stack:
        try:
            # This adapter targets small review packets. Refuse oversized workbooks
            # before constructing the two independent in-memory workbook views.
            with ZipFile(BytesIO(raw)) as archive:
                if sum(v.file_size for v in archive.infolist()) > 32 * 1024 * 1024:
                    return [
                        s.fail("workbook_size", "Use a smaller workbook or a CSV export.")
                        for s in tables
                    ]
            formula_book = load_workbook(BytesIO(raw), keep_links=False)
            stack.callback(formula_book.close)
            cached_book = load_workbook(BytesIO(raw), data_only=True, keep_links=False)
            stack.callback(cached_book.close)
        except Exception as error:
            # The parser can raise XML, ZIP or workbook-specific format errors.
            return [s.fail("workbook", f"Cannot read XLSX ({type(error).__name__}).") for s in tables]
        for item in tables:
            title = item.profile["sheet"]
            if title not in {s.title for s in formula_book.worksheets}:
                item.fail("missing_sheet", "Verify the selected worksheet name.", state="missing")
            else:
                _read_sheet(
                    item,
                    formula_book[title],
                    cached_book[title],
                    fields,
                    names,
                    converters,
                    text_fields,
                    positions,
                )
    return tables


def read_xlsx(path, name, fields, *, sheet, **profile) -> Scan:
    """Use native one-based worksheet rows and A1 addresses. Never save a workbook."""
    return _read_tables(path, {name: sheet}, fields, **profile)[0]


def inspect_workbook(path, *, sheets, packet="", **profile):
    """Review exactly the selected worksheets in caller order."""
    if isinstance(sheets, str) or len(set(sheets)) != len(sheets):
        raise ValueError("Use distinct worksheet names in a sequence.")
    tables = _read_tables(
        path,
        {s: s for s in sheets},
        FIELDS,
        converters={"qty": positive},
        text_fields=("movement", "leg", "part", "location"),
        **profile,
    )
    return explain_transfers(*tables, packet=packet)
