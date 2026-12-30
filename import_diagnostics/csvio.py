"""Strict CSV fields, one-based logical records and inclusive physical lines."""

import codecs
import csv
import re
from io import StringIO
from pathlib import Path
from typing import TextIO

from .model import Converters, Origin, Problem, Record, Scan, convert

# A western single-byte export can accept bytes from another encoder without
# an error. Detect complete UTF-8 sequences conservatively. Never auto-repair.
_UTF8_SEQUENCE = re.compile(
    rb"[\xc2-\xdf][\x80-\xbf]|"
    rb"(?:\xe0[\xa0-\xbf]|[\xe1-\xec\xee-\xef][\x80-\xbf]|\xed[\x80-\x9f])[\x80-\xbf]|"
    rb"(?:\xf0[\x90-\xbf]|[\xf1-\xf3][\x80-\xbf]|\xf4[\x80-\x8f])[\x80-\xbf]{2}"
)


def encoding_problem(data: bytes, codec: str, base: int = 0) -> Problem | None:
    if codec in {"cp1252", "iso8859-1"}:
        match = _UTF8_SEQUENCE.search(data)
        if match:
            return Problem(
                "ambiguous_encoding",
                "Possible UTF-8 bytes in a single-byte export. Confirm one encoding and re-export.",
                offset=base + match.start(),
            )
    elif codec in {"utf-8", "utf-8-sig"}:
        mark = data.find(codecs.BOM_UTF8, 1 if base == 0 else 0)
        if mark != -1:
            return Problem(
                "ambiguous_encoding",
                "Embedded byte order mark. Check for concatenated exports.",
                offset=base + mark,
            )
    return None


class StructuralError(ValueError):
    def __init__(self, problem: Problem):
        self.problem = problem
        at = (
            f"byte {problem.offset}"
            if problem.offset is not None
            else f"record {problem.record}, lines {problem.start}-{problem.end}"
        )
        super().__init__(f"{at} ({problem.code}) {problem.message}")


def header_names(fields, columns=None):
    columns = columns or {}
    if (
        not fields
        or any(not isinstance(f, str) or not f.strip() for f in fields)
        or len(set(fields)) != len(fields)
        or set(columns) - set(fields)
    ):
        raise ValueError("Supply unique fields and only map fields in that schema.")
    names = tuple(columns.get(f, f) for f in fields)
    if any(not isinstance(s, str) or not s.strip() for s in names) or len(set(names)) != len(names):
        raise ValueError("Source column names must be nonblank and unambiguous.")
    return names


def _header_message(cells, names):
    # A headerless file may start with data. Only quote names from the configured schema.
    positions = {name: [] for name in names}
    extra = []
    limit = 8
    for index, cell in enumerate(cells, 1):
        found = positions.get(cell, extra)
        if len(found) <= limit:
            found.append(str(index))

    def columns(found):
        suffix = " and more" if len(found) > limit else ""
        noun = "column" if len(found) == 1 else "columns"
        return f"{noun} {', '.join(found[:limit])}{suffix}"

    details = []
    missing = [repr(name) for name, found in positions.items() if not found]
    if missing:
        details.append("Missing " + ", ".join(missing) + ".")
    for name, found in positions.items():
        if len(found) > 1:
            details.append(f"Repeated {name!r} in {columns(found)}.")
    if extra:
        details.append(f"Unexpected {columns(extra)}.")
    return " ".join(details)


def iter_csv(stream: TextIO, names: tuple[str, ...], delimiter=","):
    """Yield columns in requested order, retaining every physical line."""
    reader = csv.reader(stream, strict=True, delimiter=delimiter)
    order = None
    number = 0
    while True:
        start = reader.line_num + 1
        try:
            cells = next(reader)
        except StopIteration:
            if not number:
                raise StructuralError(Problem("header", "Missing header.", 1, 1, 1)) from None
            return
        except csv.Error as error:
            raise StructuralError(
                Problem("csv", str(error), number + 1, start, max(start, reader.line_num))
            ) from error
        number += 1
        end = reader.line_num
        if order is None:
            if len(cells) != len(names) or set(cells) != set(names):
                raise StructuralError(
                    Problem("header", _header_message(cells, names), number, start, end)
                )
            order = tuple(cells.index(name) for name in names)
            continue
        if len(cells) != len(names):
            raise StructuralError(
                Problem(
                    "column_count",
                    f"Expected {len(names)} fields, found {len(cells)}.",
                    number,
                    start,
                    end,
                )
            )
        yield Origin(number, start, end), tuple(cells[i] for i in order)


def read_csv(
    path: Path | str,
    name: str,
    fields,
    *,
    encoding="utf-8-sig",
    delimiter=",",
    columns: dict[str, str] | None = None,
    converters: Converters | None = None,
) -> Scan:
    """Read one named table. No type inference, fallback decoding or silent trimming."""
    path = Path(path)
    fields = tuple(fields)
    names = header_names(fields, columns)
    converters = converters or {}
    if set(converters) - set(fields):
        raise ValueError("Each converter needs a declared field.")
    if len(delimiter) != 1 or delimiter in '\r\n"':
        raise ValueError("Choose one non-quote field separator.")
    scan = Scan(
        name,
        path.name,
        "csv",
        {
            "encoding": encoding,
            "delimiter": delimiter,
            "columns": dict(zip(fields, names)),
        },
    )
    raw = scan.load(path)
    if raw is None:
        return scan
    try:
        codec = codecs.lookup(encoding).name
        problem = encoding_problem(raw, codec)
        if problem:
            return scan.fail(problem.code, problem.message, offset=problem.offset)
        if codec in {"utf-16", "utf-32"}:
            text = codecs.getincrementaldecoder(codec)().decode(raw, final=True)
        else:
            text = raw.decode(encoding, errors="strict")
    except UnicodeDecodeError as error:
        return scan.fail(
            "encoding",
            f"Cannot decode as {encoding}. Check the export encoding.",
            offset=len(raw) - len(error.object) + error.start,
        )
    except UnicodeError:
        return scan.fail("encoding", "Check the byte order mark and encoding.", offset=0)
    except LookupError:
        return scan.fail("encoding", f"Unknown encoding {encoding!r}.")
    try:
        for origin, values in iter_csv(StringIO(text, newline=""), names, delimiter):
            cells = {}
            for key, value in zip(fields, values, strict=True):
                cell = convert(value, converters.get(key))
                if cell.state == "invalid":
                    scan.problems.append(
                        Problem("invalid_value", f"Check {key}.", **origin.export(), field=key)
                    )
                cells[key] = cell
            scan.rows.append(Record(name, origin, cells))
    except StructuralError as error:
        scan.problems.append(error.problem)
        scan.state = "invalid"
    scan.profile["records_read"] = len(scan.rows)
    return scan.finish()
