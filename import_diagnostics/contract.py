"""Validation and lookup for a portable v1 report. No knowledge of application rules."""

import re
from pathlib import PureWindowsPath

from .model import VERSION, fingerprint


def _count(value):
    return type(value) is int and value >= 1


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _check_source(source):
    path = PureWindowsPath(source["file"])
    _require(
        not path.anchor and ".." not in path.parts and path.name, "Evidence filenames must be relative."
    )
    if source["state"] == "complete" or source["sha256"] is not None:
        _require(
            isinstance(source["sha256"], str) and re.fullmatch("[a-f0-9]{64}", source["sha256"]),
            "A completed file needs a content version.",
        )
    if source["kind"] == "xlsx":
        _require(source["profile"].get("sheet"), "Select a worksheet.")
    _require(
        isinstance(source["rows"], list) and isinstance(source["profile"], dict),
        "Invalid observations or reading profile.",
    )
    if source["state"] == "complete" or source["rows"]:
        profile = source["profile"]
        if source["kind"] in ("csv", "xlsx", "dbf"):
            fields = profile.get("columns") or profile.get("positions")
            _require(
                isinstance(fields, dict)
                and fields
                and all(isinstance(label, str) and label.strip() for label in fields.values())
                and len(set(fields.values())) == len(fields),
                "Invalid source mapping.",
            )
        if source["kind"] == "xlsx":
            _check_xlsx(profile)
        elif source["kind"] == "dbf":
            _check_dbf(profile)


def _check_xlsx(profile):
    headers, row = profile["headers"], profile["header_row"]
    fields = profile["columns"] or profile["positions"]
    _require(_count(row) and set(headers) == set(fields), "Missing worksheet headers.")
    used = set()
    for key, header in headers.items():
        match = re.fullmatch(r"([A-Z]{1,3})" + str(row), header["address"])
        _require(match, "Invalid worksheet header address.")
        column = match.group(1)
        _require(
            column not in used and (len(column) < 3 or column <= "XFD"),
            "Duplicate or out-of-range worksheet column.",
        )
        used.add(column)
        if profile["positions"] is not None:
            _require(column == fields[key].upper(), "Worksheet header and position mapping disagree.")
        else:
            _require(header["text"] == fields[key], "Worksheet header and name mapping disagree.")


def _check_dbf(profile):
    layout = profile["layout"]
    _require(
        isinstance(layout, dict)
        and set(layout) == set(profile["columns"].values())
        and profile["header_size"] == 33 + 32 * len(layout)
        and type(profile["record_count"]) is int
        and profile["record_count"] >= 0
        and _count(profile["record_size"]),
        "Invalid DBF layout or header.",
    )
    offset = 1  # The deletion marker occupies byte zero of each record.
    for field in sorted(layout.values(), key=lambda f: f["offset"]):
        _require(
            _count(field["offset"])
            and field["offset"] == offset
            and _count(field["width"])
            and field["type"] in ("C", "N"),
            "Overlapping or invalid DBF field layout.",
        )
        offset += field["width"]
    _require(offset == profile["record_size"], "DBF fields must fit the declared record.")


def _line_breaks(values):
    return sum(len(re.findall(r"\r\n|[\r\n]", value)) for value in values)


def _check_positions(source):
    """Check reader declarations independently of the consumer's business rules."""
    profile, rows = source["profile"], source["rows"]
    kind = source["kind"]
    if kind == "dbf" and "header_size" in profile:
        seen = set()
        for row in (*rows, *profile["deleted"]):
            n = row["record"]
            _require(
                _count(n) and n <= profile["record_count"] and n not in seen,
                "Invalid or repeated physical DBF record.",
            )
            seen.add(n)
            _require(
                row["offset"] == profile["header_size"] + (n - 1) * profile["record_size"],
                "DBF record offset and layout disagree.",
            )
        if source["state"] == "complete":
            _require(len(seen) == profile["record_count"], "A DBF record is unaccounted for.")
    if kind not in ("csv", "xlsx"):
        return
    selection = profile.get("selection")
    count = profile.get("records_read")
    header = profile["header_row"] if kind == "xlsx" else 1
    if source["state"] == "complete" or rows:
        _require(count is not None, "No count for the declared observations.")
    if selection is not None:
        _require(
            kind == "csv"
            and isinstance(selection, dict)
            and selection
            and selection["field"] in profile["columns"]
            and isinstance(selection["equals"], str),
            "Invalid selection.",
        )
    if count is not None:
        _require(
            type(count) is int and count >= 0 and (selection or count == len(rows)),
            "The scan length does not match the observations.",
        )
    previous_record = previous_end = header
    if rows and kind == "csv":
        previous_end += _line_breaks(profile["columns"].values())
    for expected, row in enumerate(rows, header + 1):
        if selection:
            _require(
                row["cells"][selection["field"]]["raw"] == selection["equals"]
                and count is not None
                and row["record"] <= header + count,
                "Evidence is outside the declared selection.",
            )
        else:
            _require(row["record"] == expected, "Missing record in an unfiltered scan.")
        if kind == "csv":
            distance = row["record"] - previous_record
            earliest = previous_end + distance
            _require(
                row["start"] >= earliest
                and (distance > 1 or row["start"] == earliest)
                and row["end"] == row["start"] + _line_breaks(c["raw"] for c in row["cells"].values()),
                "Overlapping or impossible CSV line spans.",
            )
            previous_record = row["record"]
            previous_end = row["end"]


def _check_row(source, row):
    _require(_count(row["record"]), "Invalid record number.")
    kind = source["kind"]
    if kind == "csv":
        _require(
            row["record"] > 1
            and _count(row.get("start"))
            and _count(row.get("end"))
            and row["start"] <= row["end"],
            "Invalid CSV line span.",
        )
    elif kind == "dbf":
        _require(
            type(row.get("offset")) is int and row["offset"] >= 0, "Invalid physical record offset."
        )
    _require(isinstance(row["cells"], dict) and row["cells"], "Missing source cells.")
    profile = source["profile"]
    fields = profile.get("columns") or profile.get("positions")
    if fields:
        _require(set(fields) == set(row["cells"]), "The mapped fields and evidence disagree.")
    for field, cell in row["cells"].items():
        _require(isinstance(field, str) and field.strip(), "Invalid source field.")
        _require(
            cell["state"] in ("value", "blank", "invalid", "untrusted", "error"), "Unknown cell state."
        )
        _require(cell["raw"] is None or isinstance(cell["raw"], str), "Invalid raw representation.")
        _require((cell["value"] is None) == (cell["state"] != "value"), "Inconsistent cell state.")
        if cell["state"] == "value":
            _require(
                type(cell["value"]) in (str, bool, int, float) and cell["raw"] not in ("", None),
                "Expected a scalar and its original value.",
            )
        elif cell["state"] == "blank":
            _require(cell["raw"] in ("", None), "A nonempty value cannot be a blank.")
        if kind == "xlsx":
            _require(
                isinstance(cell.get("address"), str)
                and re.fullmatch(r"[A-Z]{1,3}" + str(row["record"]), cell["address"]),
                "Cell address and worksheet row disagree.",
            )
            if "headers" in profile:
                column = re.sub(r"\d+$", "", profile["headers"][field]["address"])
                _require(
                    cell["address"] == column + str(row["record"]),
                    "Cell address and mapped worksheet column disagree.",
                )
        elif kind == "dbf" and "layout" in profile:
            spec = profile["layout"][profile["columns"][field]]
            details = cell["details"]
            stored = details["stored"]
            _require(
                isinstance(stored, str) and details["type"] == spec["type"],
                "DBF field type and native storage disagree.",
            )
            codec = "ascii" if spec["type"] == "N" else profile["encoding"]
            try:
                width = len(stored.encode(codec))
            except (UnicodeError, LookupError) as error:
                raise ValueError("DBF storage does not match its code page.") from error
            raw = stored.strip(" ") if spec["type"] == "N" else stored.rstrip(" ")
            _require(
                width == spec["width"] and cell["raw"] == raw,
                "DBF field width or text disagrees with storage.",
            )
            _require(
                details["offset"] == row["offset"] + spec["offset"],
                "Field offset and DBF layout disagree.",
            )


def _check_location(item, sources, rows):
    location = item["location"]
    name = location["source"]
    _require(name in sources, "Unknown finding location.")
    for key in ("record", "start", "end"):
        _require(key not in location or _count(location[key]), "Invalid diagnostic position.")
    if "offset" in location:
        _require(type(location["offset"]) is int and location["offset"] >= 0, "Invalid byte offset.")
    for key in ("field", "address"):
        _require(key not in location or isinstance(location[key], str), "Invalid diagnostic address.")
    if "start" in location or "end" in location:
        _require(location["start"] <= location["end"], "Invalid diagnostic span.")
    key = name, location.get("record")
    if key not in rows:
        return  # A torn row or a missing header has no reliable data cells.
    row = rows[key][1]
    for field in ("start", "end"):
        if field in location:
            _require(location[field] == row[field], "Diagnostic location and record disagree.")
    if "field" in location:
        field = location["field"]
        cell = row["cells"][field]
        _require(
            any(
                (ref["source"], ref["record"]) == key and field in ref["fields"]
                for ref in item["evidence"]
            ),
            "Diagnostic and cited field disagree.",
        )
        if "address" in location:
            _require(cell["address"] == location["address"], "Diagnostic cell address disagrees.")
        if "offset" in location:
            _require(
                cell["details"]["offset"] == location["offset"], "Diagnostic field offset disagrees."
            )


class EvidenceIndex:
    """Check the declared coverage and resolve references from this exact decoded report."""

    def __init__(self, data: dict):
        if not isinstance(data, dict) or data.get("format") != VERSION:
            raise ValueError("Unsupported evidence format.")
        try:
            self._rows = {}
            self._references = {}
            self._validate(data)
        except (AttributeError, TypeError, KeyError) as error:
            raise ValueError("Malformed evidence report.") from error

    def _validate(self, data):
        _require(
            data.get("revision") == fingerprint({k: v for k, v in data.items() if k != "revision"}),
            "The evidence revision does not match its contents.",
        )
        _require(data["sources"] and isinstance(data["sources"], dict), "No declared sources.")
        _require(
            all(isinstance(data.get(k), list) for k in ("issues", "results", "gaps")),
            "Missing review decisions.",
        )
        complete = not data["gaps"]
        for name, source in data["sources"].items():
            _require(name.strip(), "Blank source role.")
            _check_source(source)
            complete = complete and source["state"] == "complete"
            last = 0
            for row in source["rows"]:
                _check_row(source, row)
                _require(row["record"] > last, "Duplicate or unordered record identity.")
                last = row["record"]
                self._rows[name, last] = (source, row)
            _check_positions(source)
        status = "incomplete" if not complete else ("review" if data["issues"] else "ok")
        _require(
            data["complete"] is complete and data["status"] == status, "Inconsistent coverage claim."
        )
        _require(
            complete or not (data["results"] or data.get("checks")),
            "A partial review cannot certify results.",
        )
        for kind in ("issues", "results", "checks", "excluded"):
            for item in data.get(kind, []):
                if "identity" in item or kind == "checks":
                    _require(_identity(item["identity"]), "Invalid evidence identity.")
                if "required_checks" in item:
                    needed = item["required_checks"]
                    _require(
                        kind == "issues"
                        and isinstance(needed, list)
                        and needed
                        and all(_identity(key) for key in needed),
                        "Invalid confirmation requirements.",
                    )
                if kind == "excluded":
                    _require(item["reason"].strip(), "Missing exclusion reason.")
                references = item["evidence"]
                _require(
                    isinstance(references, list) and (references or kind == "issues"),
                    "Each result requires evidence.",
                )
                if "location" in item:
                    _check_location(item, data["sources"], self._rows)
                for ref in references:
                    key = ref["source"], ref["record"]
                    _require(
                        _count(key[1]) and key in self._rows and ref["role"].strip(),
                        "Unresolved evidence reference.",
                    )
                    cells = self._rows[key][1]["cells"]
                    fields = ref["fields"]
                    _require(
                        isinstance(fields, list)
                        and fields
                        and len(set(fields)) == len(fields)
                        and all(k in cells for k in fields),
                        "Unresolved evidence fields.",
                    )
                    self._references[id(ref)] = (ref, key, ref["role"], tuple(fields))

    def locate(self, reference: dict) -> tuple[dict, dict]:
        """Return source metadata and the complete native row for an in-report citation."""
        known = self._references.get(id(reference))
        if (
            known is None
            or known[0] is not reference
            or (reference.get("source"), reference.get("record")) != known[1]
            or not _count(reference.get("record"))
            or reference.get("role") != known[2]
            or reference.get("fields") != list(known[3])
        ):
            raise ValueError("Use a reference from this evidence revision.")
        return self._rows[known[1]]


def _identity(value):
    return isinstance(value, list) and value and all(isinstance(v, str) for v in value)


def validate_report(data: dict) -> None:
    """Check internal consistency only. Consumers own domain and authenticity checks."""
    EvidenceIndex(data)
