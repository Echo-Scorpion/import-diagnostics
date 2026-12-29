"""An aggregate can require one more digit than each valid input count."""

import csv
import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from import_diagnostics import (
    Report,
    inspect_purchases,
    inspect_reconciliation,
    load_review,
    read_csv,
    save_review,
    validate_report,
)


class QuantityLimitTests(unittest.TestCase):
    def setUp(self):
        self.limit = sys.get_int_max_str_digits()
        if not self.limit or self.limit > min(csv.field_size_limit(), 100_000):
            self.skipTest("The active integer ceiling is outside this CSV test")
        self.largest = "9" * self.limit
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.packet = self.home / "source"
        self.packet.mkdir()

    def write(self, role, text):
        path = self.packet / (role + ".csv")
        path.write_bytes(text.encode())
        return path

    def check(self, report):
        data = report.to_dict()
        validate_report(data)
        self.assertEqual(json.loads(json.dumps(data)), data)
        self.assertEqual(load_review(save_review(report, self.home / "history")), data)
        self.assertEqual(sys.get_int_max_str_digits(), self.limit)
        return data

    def test_custom_converter_can_exceed_the_json_limit(self):
        path = self.write("sizes", "size\nnext\n")
        table = read_csv(path, "sizes", ("size",), converters={"size": lambda _: int(self.largest) + 1})
        data = self.check(Report("sizes", [table]))
        self.assertEqual(data["issues"][0]["location"]["record"], 2)
        self.assertEqual(data["issues"][0]["location"]["field"], "size")
        self.assertEqual(data["sources"]["sizes"]["rows"][0]["cells"]["size"]["raw"], "next")

    def test_two_receipts_still_prove_an_excess_without_a_representable_sum(self):
        self.write("lines", "line,ordered,qty,state\nL,2027-01-01,1,active\n")
        self.write("promises", "line,confirmed,due\n")
        self.write(
            "receipts",
            f"receipt,line,qty,arrived,usable\n01,L,{self.largest},2027-01-02,\n02,L,1,2027-01-02,\n",
        )
        data = self.check(inspect_purchases(self.packet))
        self.assertEqual((data["status"], data["results"]), ("review", []))
        (issue,) = data["issues"]
        self.assertEqual(issue["code"], "over_receipt")
        self.assertIsNone(issue["context"]["received"])
        self.assertIn("digit limit", issue["message"])
        self.assertEqual(
            [(r["source"], r["record"]) for r in issue["evidence"]],
            [("lines", 2), ("receipts", 2), ("receipts", 3)],
        )

    def ledger(self, amounts, movements=""):
        for source in ("opening", "observed"):
            self.write(source, "part,lot,location,ea\n" + amounts)
        for source in ("source", "target"):
            self.write(source, "event,part,lot,from,to,qty,unit,at\n" + movements)
        report = inspect_reconciliation(
            self.packet, cutoff="2027-01-14T09:00:00Z", observed_complete=True
        )
        data = self.check(report)
        self.assertEqual((data["status"], data["results"], data["checks"]), ("incomplete", [], []))
        self.assertEqual(data["summary"]["coverage"], "partial")
        return data

    def test_three_unrepresentable_summary_totals_never_become_a_pass(self):
        data = self.ledger(f"P,L,A,{self.largest}\nP,L,B,1\n")
        for field in ("expected_ea", "replayed_ea", "observed_ea"):
            self.assertIsNone(data["summary"][field])
        self.assertEqual(len(data["issues"]), 3)
        for issue in data["issues"]:
            self.assertEqual(issue["code"], "quantity_limit")
            self.assertEqual([r["record"] for r in issue["evidence"]], [2, 3])

    def test_repair_of_a_total_needs_its_original_bin_keys(self):
        def save(amounts, previous=None):
            for name in ("opening", "observed"):
                self.write(name, "part,lot,location,ea\n" + amounts)
            report = inspect_reconciliation(
                self.packet, cutoff="2027-01-14T09:00:00Z", observed_complete=True, packet="ledger"
            )
            return save_review(report, self.home / "history", previous=previous)

        for name in ("source", "target"):
            self.write(name, "event,part,lot,from,to,qty,unit,at\n")
        first = save(f"P,L,A,{self.largest}\nP,L,B,1\n")
        missing = save("P,L,A,9\n", first)
        changes = json.loads((missing / "changes.json").read_bytes())
        self.assertEqual(len(changes["unverified"]), 3)
        self.assertEqual(changes["cleared"], [])
        fixed = save("P,L,A,9\nP,L,B,1\n", missing)
        after = json.loads((fixed / "changes.json").read_bytes())
        self.assertEqual(after["cleared"], changes["unverified"])
        self.assertEqual(after["unverified"], [])

    def test_single_location_limit_with_representable_overall_totals(self):
        # The movement raises A to the next power of ten. B falls to -1.
        data = self.ledger(f"P,L,A,{self.largest}\n", "M,P,L,B,A,1,EA,2027-01-14T09:00:00Z\n")
        self.assertEqual(str(data["summary"]["expected_ea"]), self.largest)
        (blocked,) = [i for i in data["issues"] if i["code"] == "quantity_limit"]
        self.assertEqual(blocked["subject"], "P / L / A")
        self.assertEqual(
            {r["source"] for r in blocked["evidence"]}, {"opening", "source", "target", "observed"}
        )
        self.assertEqual(
            [i["subject"] for i in data["issues"] if i["code"] == "balance_mismatch"], ["P / L / B"]
        )

    def test_disappearing_event_cannot_clear_either_affected_bin(self):
        def record(opening, observed, events, previous=None):
            self.write("opening", "part,lot,location,ea\n" + opening)
            self.write("observed", "part,lot,location,ea\n" + observed)
            for name in ("source", "target"):
                self.write(name, "event,part,lot,from,to,qty,unit,at\n" + events)
            report = inspect_reconciliation(
                self.packet, cutoff="2027-01-14T09:00:00Z", observed_complete=True, packet="counts"
            )
            return save_review(report, self.home / "history", previous=previous)

        event = "M,P,L,B,A,1,EA,2027-01-14T09:00:00Z\n"
        opening = "P,L,A,9\nP,L,B,1\n"
        for base in ("9", self.largest):
            with self.subTest(significant_digits=len(base)):
                start = f"P,L,A,{base}\nP,L,B,0\n"
                first = record(start, start, event)
                # Dropping M from both journals makes the replacement look
                # consistent. Neither earlier bin decision has its event.
                second = record(opening, opening, "", first)
                changes = json.loads((second / "changes.json").read_bytes())
                self.assertEqual(changes["cleared"], [])
                self.assertEqual(len(changes["unverified"]), 2)
                for item in changes["pending_checks"]:
                    self.assertEqual(item["missing_checks"], [["event", "M"]])
                third = record(opening, "P,L,A,10\nP,L,B,0\n", event, second)
                corrected = json.loads((third / "changes.json").read_bytes())
                self.assertEqual(corrected["cleared"], changes["unverified"])
                self.assertFalse(corrected["unverified"])
