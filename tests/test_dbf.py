"""The deletion marker belongs to a physical DBF record, never a CSV line."""

import struct
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from import_diagnostics.transfers import FIELDS

LAYOUT = (
    ("MOVEMENT", "C", 6),
    ("LEG", "C", 4),
    ("PART", "C", 10),
    ("LOCATION", "C", 3),
    ("QTY", "N", 5),
    ("LABEL", "C", 14),
)
ROWS = (
    (" ", "0007", "out", "P1", "A", "005", "Crème"),
    ("*", "0007", "out", "P1", "C", "3", "deleted"),
    (" ", "0007", "in", "P1", "B", "4", ""),
)


def dbf(rows=ROWS, layout=LAYOUT, *, driver=3, encoding="cp1252", version=3):
    header = 33 + 32 * len(layout)
    width = 1 + sum(v[2] for v in layout)
    raw = bytearray(struct.pack("<BBBBIHH20x", version, 126, 12, 28, len(rows), header, width))
    raw[29] = driver
    for name, kind, size in layout:
        raw.extend(struct.pack("<11sc4xBB14x", name.encode(), kind.encode(), size, 0))
    raw.extend(b"\r")
    for marker, *values in rows:
        raw.extend(marker.encode())
        for value, (_, kind, size) in zip(values, layout, strict=True):
            raw.extend((value.rjust(size) if kind == "N" else value.ljust(size)).encode(encoding))
    return bytes(raw) + b"\x1a"


class LegacyTests(unittest.TestCase):
    def setUp(self):
        t = TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.path = Path(t.name) / "stock.dbf"
        self.path.write_bytes(dbf())

    def test_physical_records_and_offsets(self):
        from import_diagnostics import inspect_dbf

        before = self.path.read_bytes()
        data = inspect_dbf(self.path).to_dict()
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual([p.name for p in self.path.parent.iterdir()], ["stock.dbf"])
        (issue,) = data["issues"]
        self.assertEqual(issue["code"], "quantity_mismatch")
        self.assertEqual([r["record"] for r in issue["evidence"]], [1, 3])
        scan = data["sources"]["stock"]
        width = sum(v[2] for v in LAYOUT) + 1
        self.assertEqual(scan["profile"]["deleted"], [{"record": 2, "offset": 225 + width}])
        a, b = scan["rows"]
        self.assertEqual(b["offset"], 225 + width * 2)
        self.assertNotIn("start", b)
        self.assertEqual(a["cells"]["movement"]["raw"], "0007")
        self.assertEqual(a["cells"]["label"]["raw"], "Crème")
        self.assertEqual(a["cells"]["qty"]["details"]["stored"], "  005")
        self.assertEqual(a["cells"]["qty"]["details"]["offset"], 249)
        self.assertEqual(a["cells"]["qty"]["value"], 5)

    def test_blank_numeric_and_numeric_id(self):
        from import_diagnostics import inspect_dbf

        self.path.write_bytes(dbf([ROWS[0], (" ", "0007", "in", "P1", "B", "", "")]))
        data = inspect_dbf(self.path).to_dict()
        self.assertEqual(data["issues"][0]["code"], "invalid_quantity")
        self.assertEqual(data["sources"]["stock"]["rows"][1]["cells"]["qty"]["state"], "blank")
        self.path.write_bytes(dbf(layout=(("MOVEMENT", "N", 6), *LAYOUT[1:])))
        self.assertEqual(inspect_dbf(self.path).issues[0]["code"], "untrusted_cell")

    def test_inconsistent_deletions_and_byte_addresses_are_rejected(self):
        from import_diagnostics import inspect_dbf, validate_report
        from tests.test_contract import reseal

        for mistake in ("deleted", "offset", "field"):
            data = inspect_dbf(self.path).to_dict()
            source = data["sources"]["stock"]
            if mistake == "deleted":
                source["profile"]["deleted"][0]["record"] = 3
            elif mistake == "offset":
                source["rows"][1]["offset"] -= 1
            else:
                source["rows"][0]["cells"]["qty"]["details"]["offset"] += 1
            with self.subTest(mistake=mistake), self.assertRaises(ValueError):
                validate_report(reseal(data))

    def test_no_guess_when_codepage_unknown(self):
        from import_diagnostics import read_dbf

        self.path.write_bytes(dbf(driver=0))
        self.assertFalse(read_dbf(self.path, "t", FIELDS).complete)
        table = read_dbf(self.path, "t", FIELDS, encoding="cp1252")
        self.assertTrue(table.complete)
        self.assertEqual(table.rows[0].value("label"), "Crème")
        self.assertFalse(read_dbf(self.path, "t", FIELDS, encoding="utf-8").complete)

    def test_memo_corruption_truncation_and_bad_markers(self):
        from import_diagnostics import read_dbf

        for raw, code in [
            (dbf(version=0x83), "unsupported_dbf"),
            (dbf()[:-4], "truncated_dbf"),
            (dbf() + b"extra", "dbf_tail"),
            (dbf()[:9], "dbf_header"),
            (dbf([("!", *ROWS[0][1:])]), "dbf_marker"),
        ]:
            with self.subTest(code=code):
                self.path.write_bytes(raw)
                table = read_dbf(self.path, "t", FIELDS)
                self.assertFalse(table.complete)
                self.assertEqual(table.problems[-1].code, code)

    def test_memo_presence_is_visible_but_never_resolves_unsupported_data(self):
        from import_diagnostics import inspect_dbf

        self.path.write_bytes(dbf(version=0x83))
        for state in ["missing", "present_unsupported"]:
            with self.subTest(state=state):
                data = inspect_dbf(self.path).to_dict()
                self.assertFalse(data["complete"])
                self.assertFalse(data["results"])
                memo = data["sources"]["stock"]["profile"]["memo"]
                self.assertEqual((memo["file"].lower(), memo["state"]), ("stock.dbt", state))
                self.assertNotIn("memo payload", str(data))
                self.path.with_suffix(".DBT").write_bytes(b"memo payload")

    def test_possible_utf8_among_western_fixed_fields_is_not_auto_repaired(self):
        from import_diagnostics import read_dbf

        raw = dbf().replace(b"Cr\xe8me ", b"Cr\xc3\xa8me")
        self.path.write_bytes(raw)
        scan = read_dbf(self.path, "stock", FIELDS)
        self.assertFalse(scan.complete)
        problem = scan.problems[-1]
        self.assertEqual(
            (problem.code, problem.record, problem.field, problem.offset),
            ("ambiguous_encoding", 1, "label", raw.index(b"\xc3")),
        )
