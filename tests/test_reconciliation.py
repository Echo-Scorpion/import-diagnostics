"""Independent balance oracles. Equal totals can conceal a wrong destination."""

import shutil
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
CUT = "2027-01-14T10:00:00Z"


class ReconciliationTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.packet = Path(temp.name) / "ledger"
        shutil.copytree(ROOT / "demo/reconciliation", self.packet)
        self.target = self.packet / "target.csv"
        self.observed = self.packet / "observed.csv"

    def review(self, **kwargs):
        from import_diagnostics import inspect_reconciliation

        return inspect_reconciliation(
            self.packet,
            cutoff=kwargs.pop("cutoff", CUT),
            observed_complete=kwargs.pop("observed_complete", True),
            **kwargs,
        ).to_dict()

    def fix_target(self):
        self.target.write_bytes((self.packet / "source.csv").read_bytes())

    def test_two_corrections_are_independent(self):
        first = self.review()
        self.assertEqual(first["status"], "review")
        totals = first["summary"]
        self.assertEqual(
            (totals["expected_ea"], totals["replayed_ea"], totals["observed_ea"]), (24, 24, 24)
        )
        self.assertEqual(totals["first_divergence"], "M2")
        journal, to_b, to_c = first["issues"]
        self.assertEqual([e["source"] for e in journal["evidence"]], ["source", "target"])
        self.assertEqual([e["fields"] for e in journal["evidence"]], [["to"], ["to"]])
        self.assertEqual(
            (to_b["context"]["location"], to_b["context"]["expected"], to_b["context"]["observed"]),
            ("B", 6, 0),
        )
        self.assertFalse(any(e["source"] == "observed" for e in to_b["evidence"]))
        self.assertEqual(to_c["context"]["expected"], 0)
        self.assertEqual(to_c["context"]["observed"], 6)
        self.assertIn(("observed", 3), [(e["source"], e["record"]) for e in to_c["evidence"]])
        self.assertEqual(to_c["context"]["part"], "0007")
        self.fix_target()
        second = self.review()
        self.assertIsNone(second["summary"]["first_divergence"])
        self.assertEqual([i["code"] for i in second["issues"]], ["balance_mismatch"] * 2)
        self.assertEqual(second["status"], "review")
        self.observed.write_text(self.observed.read_text().replace(",C,", ",B,"))
        third = self.review()
        self.assertEqual((third["status"], third["issues"]), ("ok", []))
        self.assertEqual(len({v["revision"] for v in (first, second, third)}), 3)
        self.assertEqual(len(third["results"]), 2)

    def test_unavailable_and_empty_journals_differ(self):
        self.target.unlink()
        missing = self.review()
        self.assertEqual(
            (missing["status"], missing["summary"]["coverage"]), ("incomplete", "snapshot_only")
        )
        self.assertIsNone(missing["summary"]["first_divergence"])
        self.assertIsNone(missing["summary"]["replayed_ea"])
        self.assertEqual([i["code"] for i in missing["issues"]].count("balance_mismatch"), 2)
        self.assertFalse(missing["results"])
        self.target.write_text("event,part,lot,from,to,qty,unit,at\n")
        empty = self.review()
        self.assertEqual(empty["status"], "review")
        self.assertEqual(empty["summary"]["first_divergence"], "M2")
        self.assertEqual(empty["summary"]["replayed_ea"], 24)
        self.assertEqual(empty["issues"][0]["code"], "missing_target_event")

    def test_cutoff_is_inclusive_and_excluded_rows_remain_visible(self):
        self.fix_target()
        with self.target.open("a") as fp:
            fp.write("M3,0007,L1,A,D,1,EA,2027-01-14T10:00:01Z\n")
        data = self.review()
        self.assertEqual(data["summary"]["excluded"], [{"source": "target", "record": 3}])
        self.assertIsNone(data["summary"]["first_divergence"])
        later = self.review(cutoff="2027-01-14T10:00:01Z")
        self.assertEqual(later["summary"]["first_divergence"], "M3")
        self.assertEqual(later["issues"][0]["code"], "unexpected_target_event")

    def test_partial_snapshot_cannot_invent_zero(self):
        data = self.review(observed_complete=False)
        self.assertEqual(data["status"], "incomplete")
        self.assertFalse(data["results"])
        self.assertIsNone(data["summary"]["observed_ea"])
        self.assertIn("partial_snapshot", [i["code"] for i in data["issues"]])
        # Both journals establish an independent 6 versus 0 discrepancy. Only
        # the missing observation is unknown. Do not drop the journal finding.
        (b,) = (i["context"] for i in data["issues"] if i.get("context", {}).get("location") == "B")
        self.assertEqual((b["expected"], b["replayed"], b["observed"]), (6, 0, None))
        self.fix_target()
        fixed = self.review(observed_complete=False)
        self.assertEqual(fixed["status"], "incomplete")
        self.assertFalse(any(i.get("context", {}).get("location") == "B" for i in fixed["issues"]))

    def test_damaged_tail_retains_multiline_origin_without_divergence(self):
        self.target.write_text(
            "event,part,lot,from,to,qty,unit,at\n"
            'M2,0007,"L\n1",A,C,6,EA,2027-01-14T09:00:00Z\n'
            'M3,"unfinished\n'
        )
        data = self.review()
        self.assertEqual(data["status"], "incomplete")
        self.assertEqual(data["sources"]["target"]["rows"][0]["end"], 3)
        self.assertIsNone(data["summary"]["first_divergence"])
        self.assertEqual(data["issues"][0]["location"]["start"], 4)

    def test_duplicate_ids_and_unknown_units_block_replay(self):
        with self.target.open("a") as fp:
            fp.write("M2,0007,L1,A,B,6,EA,2027-01-14T09:30:00Z\n")
        data = self.review()
        repeated = next(i for i in data["issues"] if i["code"] == "duplicate_event")
        self.assertEqual([r["record"] for r in repeated["evidence"]], [2, 3])
        self.assertIsNone(data["summary"]["replayed_ea"])
        self.assertIsNone(data["summary"]["first_divergence"])
        self.fix_target()
        self.target.write_text(self.target.read_text().replace(",EA,", ",BOX,"))
        data = self.review()
        self.assertIn("unknown_unit", [i["code"] for i in data["issues"]])
        self.assertIsNone(data["summary"]["replayed_ea"])
        self.assertFalse(data["results"])
