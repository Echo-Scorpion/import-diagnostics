"""Trace typed fields and validation issues to records in small UTF-8 CSV files."""

import csv
from collections import defaultdict
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

Schema = Mapping[str, Callable[[str], object]]


class ColumnError(ValueError):
    """The caller supplied an inconsistent column definition."""


@dataclass(frozen=True)
class Origin:
    file: str
    record: int
    start: int
    end: int


@dataclass(frozen=True)
class Row:
    raw: Mapping[str, str]
    data: Mapping[str, object]
    origin: Origin


@dataclass(frozen=True)
class Issue:
    code: str
    columns: tuple[str, ...]
    sources: tuple[Origin, ...]
    message: str


@dataclass(frozen=True)
class Table:
    rows: tuple[Row, ...]
    issues: tuple[Issue, ...]


def read_table(path: Path, schema: Schema, *, unique: tuple[str, ...] = ()) -> Table:
    """Read a small table. Any issue withholds all rows.

    A converter signals a bad field by raising ValueError. A uniqueness rule uses
    converted values, which must be hashable. I/O and UTF-8 errors propagate.
    """
    if not schema or any(not name or not callable(fn) for name, fn in schema.items()):
        raise ColumnError("Specify named columns and one parser per column.")
    if len(set(unique)) != len(unique) or not set(unique) <= set(schema):
        raise ColumnError("The key must contain distinct columns from this schema.")

    rows: list[Row] = []
    issues: list[Issue] = []
    groups: dict[tuple, list[Origin]] = defaultdict(list)
    header = None
    record = 0

    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        while True:
            start = reader.line_num + 1
            try:
                fields = next(reader)
            except StopIteration:
                if header is None:
                    origin = Origin(path.name, 1, 1, 1)
                    issues.append(Issue("header", tuple(schema), (origin,), "Missing header."))
                break
            except csv.Error as exc:
                origin = Origin(path.name, record + 1, start, max(start, reader.line_num))
                issues.append(Issue("csv", (), (origin,), str(exc)))
                break

            record += 1
            origin = Origin(path.name, record, start, reader.line_num)
            if header is None:
                if len(fields) != len(schema) or set(fields) != set(schema):
                    hint = "Expected exactly one of each header in [" + ", ".join(schema) + "]."
                    issues.append(Issue("header", tuple(schema), (origin,), hint))
                    break
                header = fields
                continue
            if len(fields) != len(header):
                hint = f"Expected {len(header)} fields, received {len(fields)}."
                issues.append(Issue("column_count", (), (origin,), hint))
                continue

            raw = dict(zip(header, fields, strict=True))
            data = {}
            for name, parse in schema.items():
                try:
                    data[name] = parse(raw[name])
                except ValueError as exc:
                    issues.append(Issue("invalid_value", (name,), (origin,), str(exc)))

            if unique and all(name in data for name in unique):
                groups[tuple(data[name] for name in unique)].append(origin)
            if len(data) == len(header):
                rows.append(Row(MappingProxyType(raw), MappingProxyType(data), origin))

    for sources in groups.values():
        if len(sources) > 1:
            issues.append(Issue("duplicate_key", unique, tuple(sources), "Repeated key."))
    return Table(() if issues else tuple(rows), tuple(issues))
