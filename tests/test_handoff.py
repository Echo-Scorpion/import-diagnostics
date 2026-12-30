"""The handoff crosses the JSON boundary. Neither consumer imports an ERP package."""

import json
import shutil
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from import_diagnostics import inspect_purchases, inspect_reconciliation, load_review, save_review

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "prototype/examples"
CUT = "2027-01-14T10:00:00Z"


class HandoffTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_new_csv_layouts_share_one_transfer_decision(self):
        from demo.layouts import inspect_export
        from import_diagnostics import inspect_transfers, validate_report

        packet = ROOT / "examples/01-multiline-mismatch"
        self.assertEqual(
            inspect_export(packet, "standard").to_dict(), inspect_transfers(packet).to_dict()
        )
        # The receiving leg comes first. The sending label wraps, so the two
        # physical spans are 2 and 3–4 even when the source columns move.
        variants = (
            (
                "dock",
                "dispatch.csv",
                "utf-8-sig",
                "Ticket;leg;part;location;Units;label\r\n"
                '0007;in;0007,XL;B;4;\r\n0007;out;0007,XL;A;005;"Crème\r\nleft"\r\n',
            ),
            (
                "warehouse",
                "warehouse.csv",
                "cp1252",
                "Note;Cases;Product;location;leg;Job No\r\n"
                ';4;0007,XL;B;in;0007\r\n"Crème\r\nleft";005;0007,XL;A;out;0007\r\n',
            ),
        )
        for layout, filename, codec, source in variants:
            with self.subTest(layout=layout):
                path = self.root / filename
                original = source.encode(codec)
                path.write_bytes(original)
                data = inspect_export(self.root, layout).to_dict()
                validate_report(data)
                self.assertEqual(data["status"], "review")
                (finding,) = data["issues"]
                self.assertEqual((finding["subject"], finding["code"]), ("0007", "quantity_mismatch"))
                self.assertEqual([ref["record"] for ref in finding["evidence"]], [2, 3])
                table = data["sources"]["transfers"]
                self.assertEqual(table["file"], filename)
                incoming, outgoing = table["rows"]
                self.assertEqual((incoming["start"], incoming["end"]), (2, 2))
                self.assertEqual((outgoing["start"], outgoing["end"]), (3, 4))
                self.assertEqual(incoming["cells"]["label"]["state"], "blank")
                self.assertEqual(outgoing["cells"]["label"]["raw"], "Crème\r\nleft")
                self.assertEqual(outgoing["cells"]["part"]["raw"], "0007,XL")
                self.assertEqual(outgoing["cells"]["qty"]["raw"], "005")
                self.assertEqual(outgoing["cells"]["qty"]["value"], 5)
                self.assertEqual(path.read_bytes(), original)

    def test_independent_assembly_caller_keeps_slot_occurrences(self):
        from demo.slots import inspect_slots

        clean = inspect_slots(EXAMPLES / "clean-change").to_dict()
        self.assertEqual(clean["status"], "ok")
        self.assertEqual(len(clean["results"]), 9)
        self.assertEqual(
            [r["subject"] for r in clean["results"][:2]], ["CART-A / left", "CART-A / right"]
        )
        self.assertEqual(clean["results"][6]["values"]["child"], "0007,CLIP")
        self.assertEqual([r["source"] for r in clean["results"][6]["evidence"]], ["assemblies", "stock"])
        duplicate = inspect_slots(EXAMPLES / "duplicate-slot").to_dict()
        (finding,) = duplicate["issues"]
        self.assertEqual(finding["code"], "duplicate_slot")
        self.assertEqual([r["record"] for r in finding["evidence"]], [2, 11])
        unknown = inspect_slots(EXAMPLES / "unknown-part").to_dict()
        self.assertEqual(unknown["issues"][0]["code"], "unknown_child")
        self.assertEqual(unknown["issues"][0]["evidence"][0]["record"], 9)

    def test_receipts_are_counted_once_and_promise_evidence_is_retained(self):
        from demo.handoff import physical_receipts

        folder = self.root / "orders"
        shutil.copytree(ROOT / "demo/purchasing", folder)
        receipts = folder / "receipts.csv"
        receipts.write_text(receipts.read_text().replace("R3,P1,5", "R3,P1,4"))
        old = save_review(inspect_purchases(folder, packet="PO"), self.root)
        data = load_review(old)
        x = physical_receipts(data, "X")
        self.assertEqual(
            x,
            {
                "received": 4,
                "documented_cleared": 0,
                "clearance_unknown": 4,
                "receipt_records": [2],
                "promise_records": [2, 3, 4],
            },
        )
        p = physical_receipts(data, "P1")
        self.assertEqual(
            (p["received"], p["receipt_records"], p["promise_records"]), (10, [3, 4], [5, 6, 7])
        )
        receipts.write_text(receipts.read_text().replace("01-06,\n", "01-06,2027-01-08\n"))
        new = save_review(inspect_purchases(folder, packet="PO"), self.root, previous=old)
        updated = load_review(new)
        self.assertEqual(physical_receipts(updated, "X")["documented_cleared"], 4)
        self.assertEqual(physical_receipts(updated, "P1"), p)
        self.assertEqual(physical_receipts(load_review(old), "X"), x)
        # A duplicate cannot generate a positive handoff, even if its quantity is identical.
        with receipts.open("a") as fp:
            fp.write("R1,X,4,2027-01-06,2027-01-08\n")
        duplicate = inspect_purchases(folder, packet="PO").to_dict()
        with self.assertRaises(ValueError):
            physical_receipts(duplicate, "X")

    def test_journal_and_snapshot_corrections_have_different_witnesses(self):
        from demo.handoff import mismatch_locations

        folder = self.root / "ledger"
        shutil.copytree(ROOT / "demo/reconciliation", folder)

        def record(previous=None):
            report = inspect_reconciliation(folder, cutoff=CUT, observed_complete=True, packet="R")
            return save_review(report, self.root, previous=previous)

        first = record()
        original = mismatch_locations(load_review(first))
        self.assertEqual(original["event"], "M2")
        self.assertEqual(original["journal"], [("source.csv", 2, "B"), ("target.csv", 2, "C")])
        self.assertEqual(original["balances"], {"B": (6, 0), "C": (0, 6)})
        shutil.copyfile(folder / "source.csv", folder / "target.csv")
        second = record(first)
        r2 = mismatch_locations(load_review(second))
        self.assertIsNone(r2["event"])
        self.assertEqual(r2["balances"], original["balances"])
        changes = json.loads((second / "changes.json").read_bytes())
        self.assertEqual(changes["cleared"], [{"subject": "M2", "code": "event_mismatch"}])
        observed = folder / "observed.csv"
        observed.write_text(observed.read_text().replace(",C,", ",B,"))
        last = record(second)
        self.assertEqual(load_review(last)["status"], "ok")
        self.assertEqual(mismatch_locations(load_review(last))["balances"], {})
        self.assertEqual(mismatch_locations(load_review(first)), original)
        # The current balance comparison passes, but C is absent from every
        # current input. It has no positive evidence for the earlier finding.
        missing_c = {"subject": "0007 / L1 / C", "code": "balance_mismatch"}
        self.assertEqual(json.loads((last / "changes.json").read_bytes())["unverified"], [missing_c])
        with observed.open("a") as out:
            out.write("0007,L1,C,0\n")
        confirmed = record(last)
        self.assertEqual(json.loads((confirmed / "changes.json").read_bytes())["cleared"], [missing_c])
        (folder / "target.csv").unlink()
        shutil.copyfile(ROOT / "demo/reconciliation/observed.csv", observed)
        missing = mismatch_locations(load_review(record()))
        self.assertIsNone(missing["event"])
        self.assertEqual(missing["balances"], original["balances"])
        self.assertEqual(missing["coverage"], "snapshot_only")

    def test_held_out_slot_after_wrapped_label_and_missing_catalog(self):
        from demo.slots import inspect_slots

        stock = self.root / "stock.csv"
        stock.write_text("part,on_hand,held\n0007,10,0\n7,5,0\n")
        assemblies = self.root / "assemblies.csv"
        assemblies.write_text(
            'parent,slot,child,qty\n"P\n1",left,0007,01\nP2,right,7,2\n"P\n1",left,7,1\n'
        )
        data = inspect_slots(self.root).to_dict()
        (issue,) = data["issues"]
        self.assertEqual([e["record"] for e in issue["evidence"]], [2, 4])
        (result,) = data["results"]
        self.assertEqual(result["values"]["child"], "7")
        self.assertEqual(result["evidence"][1]["record"], 3)
        self.assertEqual(data["sources"]["assemblies"]["rows"][2]["start"], 5)
        stock.unlink()
        incomplete = inspect_slots(self.root)
        self.assertEqual((incomplete.status, incomplete.results), ("incomplete", []))
