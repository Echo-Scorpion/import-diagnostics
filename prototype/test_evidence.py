"""Acceptance examples for the shared CSV reader and two small consumers."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from review_import import (
    change,
    count,
    day,
    identifier,
    optional_day,
    positive,
    supplier,
)
from table_evidence import ColumnError, read_table

ROOT = Path(__file__).resolve().parent
PARTS = {"part": identifier, "slot": identifier, "label": str, "qty": count}


class SharedReader(unittest.TestCase):
    def read(self, text, schema=PARTS, key=("part", "slot")):
        with TemporaryDirectory(prefix="file name ") as temp:
            file = Path(temp) / "input.csv"
            file.write_text(text, encoding="utf-8", newline="")
            return read_table(file, schema, unique=key)

    def test_preserve_quoted_text_and_typed_values(self):
        report = self.read('\ufeffslot,part,label,qty\r\n001,0007,"black, 40 mm",00\r\n')
        (row,) = report.rows
        self.assertFalse(report.issues)
        self.assertEqual(
            row.data, {"part": "0007", "slot": "001", "label": "black, 40 mm", "qty": 0}
        )
        self.assertEqual(row.raw["qty"], "00")

    def test_three_duplicates_below_multiline_record(self):
        report = self.read(
            'part,slot,label,qty\n0007,L,"first\nline",2\n0007,R,ok,1\n'
            "0007,L,again,1\n0007,L,again,2\n"
        )
        (issue,) = report.issues
        self.assertEqual(issue.code, "duplicate_key")
        self.assertEqual(issue.columns, ("part", "slot"))
        self.assertEqual(
            [(x.record, x.start, x.end) for x in issue.sources],
            [(2, 2, 3), (4, 5, 5), (5, 6, 6)],
        )
        self.assertEqual(issue.sources[0].file, "input.csv")
        self.assertFalse(report.rows)

    def test_repeated_part_in_distinct_slots(self):
        result = self.read("part,slot,label,qty\nA,L,ok,1\nA,R,ok,1\n")
        self.assertEqual(len(result.rows), 2)
        self.assertFalse(result.issues)

    def test_zero_blank_missing_are_different(self):
        result = self.read("part,slot,label,qty\nA,L,x,0\nA,R,y,\nA,K,z\n")
        self.assertEqual(
            [(x.code, x.sources[0].record) for x in result.issues],
            [("invalid_value", 3), ("column_count", 4)],
        )
        self.assertEqual(result.issues[0].columns, ("qty",))
        self.assertFalse(result.rows)

    def test_invalid_quantity_does_not_hide_duplicate(self):
        result = self.read("part,slot,label,qty\nA,L,x,2\nA,L,y,bad\n")
        self.assertEqual([i.code for i in result.issues], ["invalid_value", "duplicate_key"])

    def test_invalid_headers(self):
        for h in [
            "",
            "part,part,label,qty",
            "part,,label,qty",
            "slot,part,label",
            "part,slot,label,qty,x",
        ]:
            with self.subTest(h=h):
                result = self.read(h)
                self.assertEqual(result.issues[0].code, "header")
                self.assertEqual(result.issues[0].sources[0].record, 1)

    def test_header_only(self):
        result = self.read("slot,part,label,qty\n")
        self.assertFalse(result.issues or result.rows)

    def test_unclosed_quote_points_to_bad_record(self):
        result = self.read('part,slot,label,qty\nA,L,x,1\nB,R,"bad\nline')
        (issue,) = result.issues
        (origin,) = issue.sources
        self.assertEqual(
            (issue.code, origin.record, origin.start, origin.end), ("csv", 3, 3, 4)
        )
        self.assertFalse(result.rows)

    def test_schema_error_is_different_from_a_bad_file(self):
        with self.assertRaises(ColumnError):
            self.read("part,slot,label,qty", key=("misspelling",))

    def test_omit_uniqueness_rule(self):
        result = self.read("x\nA\nA\n", {"x": str}, ())
        self.assertEqual(len(result.rows), 2)

    def test_converter_bug_is_visible(self):
        with self.assertRaises(ZeroDivisionError):
            self.read("x\n1\n", {"x": lambda _: 1 / 0}, ())


class ApplicationRules(unittest.TestCase):
    def test_calendar_policy(self):
        self.assertIsNone(optional_day(""))
        self.assertEqual(str(day("2028-02-29")), "2028-02-29")
        for text in ["2027-02-29", "20270101", "2027-W01-1", " "]:
            with self.assertRaises(ValueError):
                day(text)

    def test_piece_counts(self):
        self.assertEqual(count("0"), 0)
        for text in ["0", "-1", " 1", "1.0", "1_000", ""]:
            with self.assertRaises(ValueError):
                positive(text)

    def test_change_duplicate(self):
        issues = change(ROOT / "examples" / "duplicate-slot")
        self.assertEqual([i.code for i in issues], ["duplicate_slot"])
        self.assertEqual([o.record for o in issues[0].sources], [2, 11])

    def test_purchase_duplicate(self):
        issues = supplier(ROOT / "examples" / "duplicate-receipt")
        self.assertEqual([i.code for i in issues], ["duplicate_receipt"])
        self.assertEqual([o.record for o in issues[0].sources], [2, 3])

    def test_unknown_child(self):
        (issue,) = change(ROOT / "examples" / "unknown-part")
        self.assertEqual((issue.code, issue.sources[0].record), ("unknown_child", 9))

    def test_clearance_policy(self):
        (issue,) = supplier(ROOT / "examples" / "early-clearance")
        self.assertEqual((issue.code, issue.sources[0].record), ("before_arrival", 2))

    def test_clean_inputs(self):
        self.assertEqual(change(ROOT / "examples" / "clean-change"), [])
        self.assertEqual(supplier(ROOT / "examples" / "clean-supplier"), [])


if __name__ == "__main__":
    unittest.main()
