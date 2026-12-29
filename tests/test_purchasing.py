"""Cross-file goldens. Only the two receipt rows can change the total."""

import shutil
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


class PurchasingTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.packet = Path(temp.name) / "fictional"
        shutil.copytree(ROOT / "demo/purchasing", self.packet)
        self.receipts = self.packet / "receipts.csv"

    def review(self, **kwargs):
        from import_diagnostics import inspect_purchases

        return inspect_purchases(self.packet, **kwargs).to_dict()

    def replace(self, before, after):
        data = self.receipts.read_text()
        self.assertIn(before, data)
        self.receipts.write_text(data.replace(before, after))

    def test_over_receipt_and_identical_confirmations(self):
        data = self.review()
        self.assertEqual(data["status"], "review")
        (problem,) = data["issues"]
        self.assertEqual((problem["code"], problem["subject"]), ("over_receipt", "P1"))
        self.assertEqual(problem["context"], {"ordered": 10, "received": 11})
        # Each quantity has an origin. No promise participates in the sum.
        self.assertEqual(
            [(e["source"], e["record"]) for e in problem["evidence"]],
            [("lines", 3), ("receipts", 3), ("receipts", 4)],
        )
        (x,) = data["results"]
        self.assertEqual((x["subject"], x["values"]["received"], x["values"]["cleared"]), ("X", 4, 0))
        self.assertIsNone(x["values"]["fully_usable_on"])
        self.assertEqual([r["record"] for r in x["evidence"] if r["source"] == "promises"], [2, 3, 4])
        self.assertEqual(data["sources"]["receipts"]["rows"][0]["cells"]["usable"]["state"], "blank")

    def test_correction_and_cutoff(self):
        self.replace("R1,X,4,2027-01-06,", "R1,X,4,2027-01-06,2027-01-08")
        self.replace("R3,P1,5", "R3,P1,4")
        full = self.review()
        self.assertEqual(full["status"], "ok")
        x, p = full["results"]
        self.assertEqual((x["values"]["cleared"], x["values"]["fully_usable_on"]), (4, "2027-01-08"))
        self.assertEqual(p["values"]["received"], 10)  # 6+4, never 3*(6+4)
        self.assertEqual(p["values"]["fully_usable_on"], "2027-01-11")
        earlier = self.review(as_of="2027-01-09")["results"][1]["values"]
        self.assertEqual((earlier["received"], earlier["cleared"], earlier["pending"]), (10, 6, 4))
        self.assertIsNone(earlier["fully_usable_on"])
        before = self.review(as_of="2027-01-04")["results"][1]
        self.assertEqual(before["values"]["received"], 0)
        self.assertEqual(sum(e["role"] == "later receipt" for e in before["evidence"]), 2)

    def test_duplicate_receipt_blocks_arithmetic_for_every_affected_line(self):
        self.replace("R2,P1", "R1,P1")
        data = self.review()
        self.assertEqual(data["results"], [])
        (problem,) = data["issues"]
        self.assertEqual(problem["code"], "duplicate_receipt")
        self.assertEqual([e["record"] for e in problem["evidence"]], [2, 3])

    def test_orphan_does_not_get_synthetic_order(self):
        self.replace("R3,P1", "R3,missing")
        data = self.review()
        (problem,) = data["issues"]
        self.assertEqual(problem["code"], "unknown_line")
        self.assertEqual([e["source"] for e in problem["evidence"]], ["receipts"])

    def test_before_arrival_and_conflicting_promises(self):
        self.replace("R1,X,4,2027-01-06,", "R1,X,4,2027-01-06,2027-01-02")
        with (self.packet / "promises.csv").open("a") as fp:
            fp.write("X,2027-01-03,2027-01-08\n")
        problems = {i["code"]: i for i in self.review()["issues"]}
        self.assertIn("before_arrival", problems)
        self.assertEqual(len(problems["conflicting_confirmation"]["evidence"]), 3)

    def test_missing_table_and_bad_count(self):
        self.replace("R1,X,4", "R1,X,4.0")
        report = self.review()
        self.assertFalse(any(d["subject"] == "X" for d in report["results"]))
        self.assertIn("invalid_value", [i["code"] for i in report["issues"]])
        self.receipts.unlink()
        data = self.review()
        self.assertEqual((data["status"], data["results"]), ("incomplete", []))
