"""Read a narrow dBASE III export profile in physical record order."""

from codecs import lookup
from glob import escape
from pathlib import Path
from struct import unpack_from

from .csvio import encoding_problem, header_names
from .model import Cell, Origin, Problem, Record, Scan, convert
from .transfer_review import explain_transfers, positive
from .transfers import FIELDS

DRIVERS = {0x01: "cp437", 0x02: "cp850", 0x03: "cp1252"}


def read_dbf(
    path, name, fields, *, encoding=None, columns=None, converters=None, text_fields=()
) -> Scan:
    """Read C and whole N columns. Never compact, touch memo files or guess a code page."""
    path, fields = Path(path), tuple(fields)
    converters = converters or {}
    text_fields = set(text_fields)
    if set(converters) - set(fields) or text_fields - set(fields):
        raise ValueError("Declare all converted and text-only fields.")
    columns = {key: key.upper() for key in fields} | (columns or {})
    names = header_names(fields, columns)
    scan = Scan(
        name,
        path.name,
        "dbf",
        {
            "columns": columns,
            "deleted": [],
            "encoding": encoding,
            "requested_encoding": encoding,
            "text_fields": sorted(text_fields),
        },
    )
    raw = scan.load(path)
    if raw is None:
        return scan
    if len(raw) < 33:
        return scan.fail("dbf_header", "The DBF header is incomplete.", offset=0)
    version, count, start, width = unpack_from("<B3xIHH", raw)
    scan.profile["version"] = version
    if version == 0x83:
        sidecar = next(
            (p for p in path.parent.glob(escape(path.stem) + ".[dD][bB][tT]") if p.is_file()), None
        )
        scan.profile["memo"] = {
            "file": sidecar.name if sidecar else path.with_suffix(".dbt").name,
            "state": "present_unsupported" if sidecar else "missing",
        }
        note = "Memo file present but unsupported." if sidecar else "Missing memo file."
        return scan.fail("unsupported_dbf", f"{note} Supply an export without memos.", offset=0)
    if version != 3:
        return scan.fail("unsupported_dbf", "Use a dBASE III export without memos.", offset=0)
    if start < 65 or start > len(raw) or (start - 33) % 32 or raw[start - 1] != 13:
        return scan.fail("dbf_header", "Check the DBF descriptor length and terminator.", offset=8)
    driver = raw[29]
    encoding = encoding or DRIVERS.get(driver)
    scan.profile.update(
        driver=driver, encoding=encoding, record_count=count, record_size=width, header_size=start
    )
    if not encoding:
        return scan.fail("encoding", "Specify the export's code page.", offset=29)
    try:
        codec = lookup(encoding).name
    except LookupError:
        return scan.fail("encoding", "Unknown code page.", offset=29)
    layout, cursor = {}, 1
    for offset in range(32, start - 1, 32):
        label, kind, size, decimals = unpack_from("<11sc4xBB", raw, offset)
        try:
            label = label.split(b"\0")[0].decode("ascii")
        except UnicodeDecodeError:
            return scan.fail("dbf_header", "Use ASCII field names.", offset=offset)
        if not label.strip() or label in layout or not size:
            return scan.fail(
                "dbf_header", "Use distinct, named fields with positive widths.", offset=offset
            )
        if kind not in (b"C", b"N") or decimals:
            return scan.fail(
                "unsupported_dbf",
                "Only character and whole numeric fields are supported.",
                field=label,
                offset=offset,
            )
        layout[label] = (cursor, size, kind.decode())
        cursor += size
    if width != cursor or set(layout) != set(names):
        return scan.fail("dbf_header", "Check the record length and mapped column names.", offset=10)
    scan.profile["layout"] = {
        key: {"offset": pos, "width": size, "type": kind} for key, (pos, size, kind) in layout.items()
    }
    for number in range(1, count + 1):
        offset = start + (number - 1) * width
        if offset + width > len(raw):
            return scan.fail(
                "truncated_dbf", "Missing bytes in a declared record.", record=number, offset=offset
            )
        if raw[offset] == ord("*"):
            scan.profile["deleted"].append({"record": number, "offset": offset})
            continue
        if raw[offset] != ord(" "):
            return scan.fail("dbf_marker", "Check the deletion marker.", record=number, offset=offset)
        cells = {}
        for field, label in zip(fields, names):
            relative, size, kind = layout[label]
            at = offset + relative
            chunk = raw[at : at + size]
            if kind == "C":
                problem = encoding_problem(chunk, codec, base=at)
                if problem:
                    return scan.fail(
                        problem.code, problem.message, record=number, field=field, offset=problem.offset
                    )
            try:
                stored = chunk.decode("ascii" if kind == "N" else encoding, errors="strict")
            except (UnicodeError, LookupError) as error:
                return scan.fail(
                    "encoding",
                    "Check the declared code page or field format.",
                    record=number,
                    field=field,
                    offset=at + getattr(error, "start", 0),
                )
            text = stored.strip(" ") if kind == "N" else stored.rstrip(" ")
            details = {"stored": stored, "offset": at, "type": kind}
            if kind != "C" and field in text_fields:
                cell = Cell(text, None, "untrusted", details=details)
            else:
                cell = convert(text, converters.get(field), details=details)
            if cell.state in {"invalid", "untrusted"}:
                scan.problems.append(
                    Problem(
                        "invalid_value" if cell.state == "invalid" else "untrusted_cell",
                        f"Check {field}.",
                        record=number,
                        field=field,
                        offset=at,
                    )
                )
            cells[field] = cell
        scan.rows.append(Record(name, Origin(number, offset=offset), cells))
    end = start + width * count
    if raw[end:] not in (b"", b"\x1a"):
        return scan.fail("dbf_tail", "Unexpected data after the declared records.", offset=end)
    return scan.finish()


def inspect_dbf(path, *, packet="", **profile):
    table = read_dbf(
        path,
        Path(path).stem,
        FIELDS,
        converters={"qty": positive},
        text_fields=("movement", "leg", "part", "location"),
        **profile,
    )
    return explain_transfers(table, packet=packet)
