"""Evidence must resolve against this run, even when a filename and ordinal repeat."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from import_diagnostics import Report, explain_transfers, read_csv
from import_diagnostics.transfers import FIELDS


class IntegrityTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "counts.csv"

    def scan(self, row="A,5"):
        self.path.write_text(f"id,qty\n{row}\n")
        return read_csv(self.path, "counts", ("id", "qty"), converters={"qty": int})

    def test_reference_cannot_jump_between_versions(self):
        old = self.scan()
        new = self.scan("B,1")
        report = Report("cycle-count", [new])
        with self.assertRaisesRegex(ValueError, "evidence"):
            report.issue("count", "A", "Stale", old.rows[0].ref("count", "qty"))
        report.result("B", {"count": 1}, new.rows[0].ref("count", "qty"))
        self.assertEqual(report.to_dict()["status"], "ok")

    def test_reference_cannot_be_emptied_by_mutating_the_source(self):
        scan = self.scan()
        report = Report("cycle-count", [scan])
        row = scan.rows[0]
        report.result("A", {"count": 5}, row.ref("count", "qty"))
        expected = report.to_dict()
        scan.rows.clear()
        scan.state = "missing"
        scan.digest = None
        self.assertEqual(report.to_dict(), expected)
        with self.assertRaises(TypeError):
            row.cells["qty"] = row.cells["id"]
        with self.assertRaises(TypeError):
            row.cells["qty"].details["cached"] = 900
        self.assertEqual(report.to_dict(), expected)

    def test_report_inputs_and_result_values_are_captured_by_value(self):
        table = self.scan()
        inputs = {"warehouses": ["N", "S"]}
        report = Report("cycle-count", [table], settings=inputs)
        values = {"quantities": {"A": 5}}
        report.result("A", values, table.rows[0].ref("count", "qty"))
        facts = {"notes": ["counted twice"]}
        report.issue("verify", "A", "Verify.", table.rows[0].ref("count", "qty"), context=facts)
        expected = report.to_dict()
        inputs["warehouses"].pop()
        values["quantities"]["A"] = 11
        facts["notes"].clear()
        self.assertEqual(report.to_dict(), expected)

    def test_invalid_value_is_an_inspectable_finding(self):
        report = Report("cycle-count", [self.scan("A,1.0")])
        (problem,) = report.to_dict()["issues"]
        (ref,) = problem["evidence"]
        self.assertEqual((ref["source"], ref["record"], ref["fields"]), ("counts", 2, ["qty"]))

    def test_custom_invalid_id_cannot_become_an_accepted_transfer(self):
        def no_leading_space(text):
            if text != text.strip():
                raise ValueError("Check whitespace")
            return text

        self.path.write_text("movement,leg,part,location,qty,label\n7,out, P,A,1,T\n7,in, P,B,1,T\n")
        table = read_csv(self.path, "stock", FIELDS, converters={"part": no_leading_space})
        report = explain_transfers(table)
        self.assertFalse(report.results)
        self.assertEqual(report.status, "review")
        self.assertEqual(len(report.issues[0]["evidence"]), 2)

    def test_nonfinite_conversion_is_never_serialized_as_a_number(self):
        self.path.write_bytes(b"id,qty\n0007,NaN\n0008,inf\n")
        scan = read_csv(self.path, "counts", ("id", "qty"), converters={"qty": float})
        self.assertEqual([row.cells["qty"].state for row in scan.rows], ["invalid"] * 2)
        self.assertEqual(Report("cycle-count", [scan]).to_dict()["status"], "review")

    def test_positive_result_requires_a_real_contributor(self):
        report = Report("cycle-count", [self.scan()])
        with self.assertRaisesRegex(ValueError, "evidence"):
            report.result("A", {"count": 100})

    def test_blank_role_is_rejected(self):
        row = self.scan().rows[0]
        with self.assertRaises(ValueError):
            row.ref(" ", "id")
