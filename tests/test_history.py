"""Offline revision history must be replayable without writing to the source."""

import json
import shutil
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from import_diagnostics import inspect_purchases, inspect_transfers

ROOT = Path(__file__).resolve().parents[1]


class ReviewHistoryTests(unittest.TestCase):
    def setUp(self):
        t = TemporaryDirectory(prefix="history test ")
        self.addCleanup(t.cleanup)
        self.out = Path(t.name) / "reports"
        self.packet = Path(t.name) / "orders"
        shutil.copytree(ROOT / "demo/purchasing", self.packet)
        self.receipts = self.packet / "receipts.csv"

    def buy(self, **kwargs):
        return inspect_purchases(self.packet, packet="R1", **kwargs)

    def test_earlier_unverified_export_can_be_verified_and_extended_without_losing_the_finding(self):
        from import_diagnostics import history

        source = self.packet / "transfers.csv"
        source.write_bytes((ROOT / "examples/01-multiline-mismatch/transfers.csv").read_bytes())

        def save(previous=None):
            report = inspect_transfers(self.packet, packet="bin")
            return history.save_review(report, self.out, previous=previous)

        first = save()
        source.write_bytes(source.read_bytes().splitlines(keepends=True)[0])
        compare = history._compare

        def earlier_format(*args):
            changes = compare(*args)
            # The original development format recorded the unverified finding
            # but omitted the carry-forward data for issues with no sub-checks.
            changes.pop("comparison", None)
            changes.pop("pending_checks", None)
            return changes

        with patch.object(history, "_compare", side_effect=earlier_format):
            second = save(first)
        old = (second / "changes.json").read_bytes()
        self.assertEqual(history.verify_history(second), [second.name, first.name])
        third = save(second)
        self.assertEqual((second / "changes.json").read_bytes(), old)
        changes = json.loads((third / "changes.json").read_bytes())
        self.assertEqual(changes["unverified"], [{"subject": "0007", "code": "quantity_mismatch"}])
        self.assertEqual(history.verify_history(third), [third.name, second.name, first.name])

        def lost_finding(*args):
            changes = earlier_format(*args)
            changes["unverified"] = []
            return changes

        with patch.object(history, "_compare", side_effect=lost_finding):
            invalid = save(first)
        with self.assertRaisesRegex(ValueError, "inconsistent"):
            history.verify_history(invalid)

    def test_blank_to_date_correction_keeps_old_cell_and_distinct_revision(self):
        from import_diagnostics import load_review, save_review, verify_history

        original = save_review(self.buy(), self.out)
        original_bytes = (original / "report.json").read_bytes()
        self.receipts.write_text(self.receipts.read_text().replace("01-06,\n", "01-06,2027-01-08\n"))
        second = save_review(self.buy(), self.out, previous=original, note="Clearance confirmed")
        self.assertNotEqual(original.name, second.name)
        self.assertEqual((original / "report.json").read_bytes(), original_bytes)
        data = load_review(second)
        self.assertEqual(data["results"][0]["values"]["cleared"], 4)
        self.assertEqual(
            len([r for r in data["results"][0]["evidence"] if r["source"] == "promises"]), 3
        )
        changes = json.loads((second / "changes.json").read_text(encoding="utf-8"))
        self.assertEqual(changes["previous"], original.name)
        self.assertEqual(changes["note"], "Clearance confirmed")
        (item,) = changes["cells"]
        self.assertEqual((item["source"], item["record"], item["field"]), ("receipts", 2, "usable"))
        self.assertEqual(item["before"]["state"], "blank")
        self.assertEqual(item["after"]["value"], "2027-01-08")
        self.assertEqual(verify_history(second), [second.name, original.name])
        self.assertEqual(
            save_review(self.buy(), self.out, previous=original, note=changes["note"]), second
        )
        self.assertEqual(len(list(self.out.iterdir())), 2)

    def test_unavailable_or_changed_scope_does_not_clear_previous_findings(self):
        from import_diagnostics import compare

        old = self.buy().to_dict()
        other_cutoff = self.buy(as_of="2027-01-01").to_dict()
        with self.assertRaisesRegex(ValueError, "scope"):
            compare(old, other_cutoff)
        with self.assertRaisesRegex(ValueError, "packet"):
            compare(old, inspect_purchases(self.packet, packet="other").to_dict())
        self.receipts.unlink()
        changes = compare(old, self.buy().to_dict())
        self.assertEqual(changes["cleared"], [])
        self.assertEqual(changes["unverified"][0]["subject"], "P1")
        self.assertEqual(changes["cells"], [])
        self.assertEqual(changes["sources"][0]["after"]["state"], "missing")

    def test_removed_groups_are_not_called_fixed(self):
        from import_diagnostics import compare

        old = self.buy().to_dict()
        for path in self.packet.glob("*.csv"):
            path.write_text(
                "\n".join(line for line in path.read_text().splitlines() if "P1" not in line) + "\n"
            )
        changes = compare(old, self.buy().to_dict())
        self.assertFalse(changes["cleared"])
        self.assertEqual(changes["unverified"][0]["code"], "over_receipt")

    def test_fixed_transfer_and_tampering(self):
        from import_diagnostics import load_review, save_review, verify_history

        copy = self.packet / "transfers.csv"
        copy.write_bytes((ROOT / "examples/01-multiline-mismatch/transfers.csv").read_bytes())
        first = save_review(inspect_transfers(self.packet, packet="bin"), self.out)
        copy.write_bytes(copy.read_bytes().replace(b",4,", b",5,"))
        second = save_review(inspect_transfers(self.packet, packet="bin"), self.out, previous=first)
        changes = json.loads((second / "changes.json").read_bytes())
        self.assertEqual(changes["cleared"], [{"subject": "0007", "code": "quantity_mismatch"}])
        earlier = first / "report.json"
        earlier.write_bytes(earlier.read_bytes().replace(b"0007", b"9907"))
        with self.assertRaises(ValueError):
            load_review(first)
        with self.assertRaises(ValueError):
            verify_history(second)
        with self.assertRaises(ValueError):
            save_review(self.buy(), self.out, previous=first)

    def test_interrupted_render_and_retry(self):
        from import_diagnostics import save_review

        with patch("import_diagnostics.history.render_review", side_effect=OSError("interruption")):
            with self.assertRaises(OSError):
                save_review(self.buy(), self.out)
        self.assertTrue(not self.out.exists() or not list(self.out.iterdir()))
        final = save_review(self.buy(), self.out)
        self.assertEqual(
            {f.name for f in final.iterdir()},
            {"report.json", "changes.json", "manifest.json", "review.html"},
        )

    def test_export_is_detached_and_modified_revisions_are_rejected(self):
        from import_diagnostics import compare

        review = self.buy()
        snapshot = review.to_dict()
        snapshot["issues"].clear()
        self.assertTrue(review.issues)
        with self.assertRaisesRegex(ValueError, "revision"):
            compare(snapshot, review.to_dict())

    def test_receipt_id_equal_to_unrelated_order_is_not_confirmation(self):
        from import_diagnostics import compare

        # The duplicate is called X but belongs to P1. Order X is unrelated.
        self.receipts.write_text(
            self.receipts.read_text().replace("R2,P1", "X,P1").replace("R3,P1", "X,P1")
        )
        before = self.buy().to_dict()
        self.receipts.write_text(self.receipts.read_text().replace("X,P1", "R3,P1", 1))
        after = self.buy().to_dict()
        changed = compare(before, after)
        self.assertNotIn({"subject": "X", "code": "duplicate_receipt"}, changed["cleared"])
        self.assertIn({"subject": "X", "code": "duplicate_receipt"}, changed["unverified"])

    def test_unchanged_problem_and_introduced_problem_both_appear(self):
        from import_diagnostics import compare

        old = self.buy().to_dict()
        self.receipts.write_text(self.receipts.read_text().replace("R1,X,4", "R1,X,4.5"))
        diff = compare(old, self.buy().to_dict())
        self.assertEqual(diff["unchanged"], [{"subject": "P1", "code": "over_receipt"}])
        self.assertEqual(
            diff["new"],
            [
                {
                    "subject": "receipts",
                    "code": "invalid_value",
                    "location": {
                        "source": "receipts",
                        "record": 2,
                        "field": "qty",
                        "start": 2,
                        "end": 2,
                    },
                }
            ],
        )

    def test_column_mappings_are_part_of_the_review_scope(self):
        from import_diagnostics import compare

        old = self.buy().to_dict()
        self.receipts.write_text(self.receipts.read_text().replace("arrived,usable", "arrived,cleared"))
        profiles = {"receipts": {"columns": {"usable": "cleared"}}}
        with self.assertRaisesRegex(ValueError, "scope"):
            compare(old, self.buy(profiles=profiles).to_dict())
