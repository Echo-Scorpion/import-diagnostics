"""Construct independent, fictional exports. Refuse to overwrite existing files."""

import argparse
import struct
from pathlib import Path

FIELDS = ("movement", "leg", "part", "location", "qty", "label")
LAYOUT = (
    ("MOVEMENT", "C", 7),
    ("LEG", "C", 4),
    ("PART", "C", 10),
    ("LOCATION", "C", 3),
    ("QTY", "N", 5),
    ("LABEL", "C", 20),
)


def rows(fixed=False):
    # One pair is reversed. Movement 7 must stay unchanged through the correction to 0007.
    return [
        ("0007", "out", "0007,XL", "A", "005", "Crème"),
        ("7", "in", "P2", "D", "1", "Pin"),
        ("0007", "in", "0007,XL", "B", "5" if fixed else "4", "Crème"),
        ("7", "out", "P2", "C", "1", "Pin"),
    ]


def dbf_bytes(fixed=False):
    data = rows(fixed)
    data.insert(1, ("0007", "out", "0007,XL", "A", "5", "Deleted duplicate"))
    width = 1 + sum(size for _, _, size in LAYOUT)
    start = 33 + 32 * len(LAYOUT)
    buf = bytearray(struct.pack("<BBBBIHH20x", 3, 126, 1, 2, len(data), start, width))
    buf[29] = 3  # Declared western Windows encoding
    for field, kind, size in LAYOUT:
        buf.extend(struct.pack("<11sc4xBB14x", field.encode(), kind.encode(), size, 0))
    buf.extend(b"\r")
    for n, values in enumerate(data):
        buf.extend(b"*" if n == 1 else b" ")
        for text, (_, kind, size) in zip(values, LAYOUT, strict=True):
            buf.extend((text.rjust(size) if kind == "N" else text.ljust(size)).encode("cp1252"))
    return bytes(buf) + b"\x1a"


def workbook(path, fixed=False):
    from openpyxl import Workbook

    book = Workbook()
    try:
        outgoing = book.active
        outgoing.title = "Dispatch"
        incoming = book.create_sheet("Receipt")
        for sheet in (outgoing, incoming):
            sheet.merge_cells("A1:F1")
            sheet["A1"] = "Fictional warehouse transfer"
            sheet.append(FIELDS)
        for values in rows(fixed):
            (outgoing if values[1] == "out" else incoming).append(values)
        with path.open("xb") as stream:
            book.save(stream)
    finally:
        book.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--format", choices=("dbf", "xlsx", "both"), default="both")
    args = parser.parse_args()
    for state in ("original", "corrected"):
        folder = args.folder / state
        folder.mkdir(parents=True, exist_ok=True)
        if args.format != "xlsx":
            with (folder / "stock.dbf").open("xb") as fp:
                fp.write(dbf_bytes(state == "corrected"))
        if args.format != "dbf":
            workbook(folder / "stock.xlsx", state == "corrected")


if __name__ == "__main__":
    main()
