"""Business coverage, including evidence that did not enter arithmetic."""

import shutil
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from import_diagnostics import inspect_purchases, inspect_reconciliation, save_review, validate_report

ROOT = Path(__file__).resolve().parents[1]
CUT = "2027-01-14T10:00:00Z"


class CoverageTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def copy(self, name):
        path = self.folder / name
        shutil.copytree(ROOT / "demo" / name, path)
        return path

    def reconcile(self, folder, **options):
        return inspect_reconciliation(folder, cutoff=CUT, observed_complete=True, **options)

    def test_exclusion_is_a_first_class_citation(self):
        folder = self.copy("reconciliation")
        with (folder / "target.csv").open("a") as fp:
            fp.write('LATE,0007,"Lot\nB",A,E,1,EA,2027-01-14T10:01:00Z\n')
        review = self.reconcile(folder)
        data = review.to_dict()
        validate_report(data)
        (excluded,) = data["excluded"]
        (ref,) = excluded["evidence"]
        self.assertEqual((ref["source"], ref["record"]), ("target", 3))
        self.assertIn("cutoff", excluded["reason"])
        rendered = (save_review(review, self.folder / "out") / "review.html").read_text(encoding="utf-8")
        self.assertIn("Lines 3–4", rendered)
        self.assertIn("LATE", rendered)

    def test_derived_zero_is_distinct_from_a_physical_count_of_zero(self):
        folder = self.copy("reconciliation")
        first = self.reconcile(folder).to_dict()
        b = first["issues"][1]["context"]
        self.assertEqual((b["observed"], b["observed_basis"]), (0, "absent from complete export"))
        with (folder / "observed.csv").open("a") as fp:
            fp.write("0007,L1,B,0\n")
        second = self.reconcile(folder).to_dict()
        self.assertEqual(second["issues"][1]["context"]["observed_basis"], "recorded")
        self.assertTrue(any(r["source"] == "observed" for r in second["issues"][1]["evidence"]))

    def test_unknown_history_and_matching_history_have_distinct_meanings(self):
        folder = self.copy("reconciliation")
        self.assertEqual(self.reconcile(folder).summary["journals"], "divergent")
        shutil.copyfile(folder / "source.csv", folder / "target.csv")
        self.assertEqual(self.reconcile(folder).summary["journals"], "agree")
        (folder / "target.csv").unlink()
        self.assertEqual(self.reconcile(folder).summary["journals"], "unavailable")

    def test_duplicate_balance_and_invalid_calendar_date_are_not_certified(self):
        folder = self.copy("reconciliation")
        with (folder / "opening.csv").open("a") as fp:
            fp.write("0007,L1,A,1\n")
        report = self.reconcile(folder)
        self.assertEqual(report.status, "incomplete")
        problem = next(i for i in report.issues if i["code"] == "duplicate_balance")
        self.assertEqual([r["record"] for r in problem["evidence"]], [2, 3])
        with self.assertRaises(ValueError):
            inspect_reconciliation(folder, cutoff="2027-02-29T12:00:00Z", observed_complete=True)

    def test_unknown_clearance_is_quantified_and_promises_do_not_enter_receipts(self):
        folder = self.copy("purchasing")
        data = inspect_purchases(folder).to_dict()
        self.assertEqual(data["results"][0]["values"]["clearance_unknown"], 4)
        refs = [r for item in data["excluded"] for r in item["evidence"] if r["source"] == "promises"]
        self.assertEqual([r["record"] for r in refs], [5, 6, 7])
        self.assertEqual(
            [r["source"] for r in data["issues"][0]["evidence"]], ["lines", "receipts", "receipts"]
        )

    def test_second_exporter_preserves_mapped_columns_and_distinct_encodings(self):
        folder = self.copy("purchasing")
        lines = folder / "lines.csv"
        lines.write_bytes(
            "Order;Opened;Pièces;State\nX;2027-01-01;004;active\nP1;2027-01-01;10;active\n".encode(
                "cp1252"
            )
        )
        bad = inspect_purchases(folder)
        self.assertEqual(bad.status, "incomplete")
        adapted = inspect_purchases(
            folder,
            profiles={
                "lines": {
                    "encoding": "cp1252",
                    "delimiter": ";",
                    "columns": {"line": "Order", "ordered": "Opened", "qty": "Pièces", "state": "State"},
                }
            },
        )
        self.assertEqual(adapted.issues[0]["code"], "over_receipt")
        self.assertEqual(adapted.sources["lines"].rows[0].raw["qty"], "004")
        self.assertEqual(adapted.results[0]["values"]["received"], 4)

    def test_invalid_date_duplicate_line_missing_quantity_and_inactive_order(self):
        folder = self.copy("purchasing")
        lines = folder / "lines.csv"
        for line, code in [
            ("X,2027-02-29,4,active", "invalid_value"),
            ("X,2027-01-01,4,closed", "order_state"),
            ("X,2027-01-01,,active", "required_value"),
            ("X,2027-01-01,4,active\nX,2027-01-02,4,active", "duplicate_line"),
        ]:
            with self.subTest(code=code):
                lines.write_text("line,ordered,qty,state\n" + line + "\nP1,2027-01-01,11,active\n")
                report = inspect_purchases(folder)
                self.assertIn(code, [i["code"] for i in report.issues])
                self.assertEqual([r["subject"] for r in report.results], ["P1"])
