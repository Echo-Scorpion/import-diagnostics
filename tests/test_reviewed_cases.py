"""Independent reviewer reproductions involving version changes and native positions."""

import json
import shutil
import unittest
from copy import deepcopy
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory

from import_diagnostics import (
    Report,
    compare,
    inspect_dbf,
    inspect_purchases,
    inspect_transfers,
    inspect_workbook,
    read_csv,
    save_review,
    validate_report,
    verify_history,
)
from tests.test_contract import reseal
from tests.test_dbf import dbf

ROOT = Path(__file__).resolve().parents[1]


class ReviewedCases(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "inputs"
        self.out = Path(tmp.name) / "reports"
        shutil.copytree(ROOT / "demo/purchasing", self.folder, dirs_exist_ok=True)
        self.receipts = self.folder / "receipts.csv"

    def purchase(self, data):
        self.receipts.write_bytes(data)
        return inspect_purchases(self.folder, packet="receiving").to_dict()

    def save_purchase(self, previous=None):
        return save_review(
            inspect_purchases(self.folder, packet="receiving"), self.out, previous=previous
        )

    def test_unverified_locations_and_repeated_findings_survive_later_imports(self):
        original = self.receipts.read_bytes().replace(b"R3,P1,5", b"R3,P1,4")
        # Two unmatched line IDs have the same subject. A third problem has a
        # source position and must not lose that position across multiple links.
        extra = b"R7,Y,1,2027-01-09,\nR8,Y,2,2027-01-09,\n"
        self.receipts.write_bytes(original.replace(b"R1,X,4", b"R1,X,?") + extra)
        first = self.save_purchase()
        self.receipts.write_bytes(original)
        second = self.save_purchase(first)
        third = self.save_purchase(second)
        for step in (second, third):
            changes = json.loads((step / "changes.json").read_bytes())
            pending = changes["unverified"]
            self.assertEqual(pending.count({"subject": "Y", "code": "unknown_line"}), 2)
            (invalid,) = [i for i in pending if i["code"] == "invalid_value"]
            self.assertEqual(invalid["location"]["record"], 2)
            self.assertEqual(invalid["location"]["field"], "qty")
        self.assertEqual(verify_history(third), [third.name, second.name, first.name])

    def test_moving_an_excess_receipt_requires_evidence_for_the_original_order(self):
        # There is capacity for R3 under X, but it was part of P1's 6+5.
        lines = self.folder / "lines.csv"
        lines.write_bytes(lines.read_bytes().replace(b",4,active", b",12,active"))
        original = self.receipts.read_bytes()
        before = self.purchase(original)
        moved = self.purchase(original.replace(b"R3,P1", b"R3,X"))
        self.assertEqual(moved["status"], "ok")
        changes = compare(before, moved)
        self.assertFalse(changes["cleared"])
        self.assertEqual(changes["unverified"], [{"subject": "P1", "code": "over_receipt"}])
        self.assertEqual(
            changes["pending_checks"][0]["missing_checks"], [["assigned-receipt", "R3", "P1"]]
        )

    def test_confirmations_need_the_original_number_of_observations(self):
        self.receipts.write_bytes(self.receipts.read_bytes().replace(b"R3,P1,5", b"R3,P1,4"))
        path = self.folder / "promises.csv"
        original = path.read_bytes()
        # Two identical promises plus one conflict. Dropping the dissenter
        # leaves a single due date but only two of three observations.
        path.write_bytes(original + b"X,2027-01-03,2027-01-08\n")
        first = self.save_purchase()
        path.write_bytes(original)
        second = self.save_purchase(first)
        third = self.save_purchase(second)
        issue = {"subject": "X", "code": "conflicting_confirmation"}
        for step in (second, third):
            changes = json.loads((step / "changes.json").read_bytes())
            self.assertFalse(changes["cleared"])
            self.assertEqual(changes["unverified"], [issue])
        # A complete corrected export can also contain new agreeing observations.
        path.write_bytes(original + b"X,2027-01-03,2027-01-07\n" * 2)
        fourth = self.save_purchase(third)
        self.assertEqual(json.loads((fourth / "changes.json").read_bytes())["cleared"], [issue])
        self.assertEqual(len(verify_history(fourth)), 4)

    def test_blocked_order_keeps_every_promise_origin_visible(self):
        original = self.receipts.read_bytes().replace(b"R3,P1,5", b"R3,P1,4")
        self.receipts.write_bytes(original + b"R1,X,4,2027-01-06,\n")
        first = self.save_purchase()
        data = json.loads((first / "report.json").read_bytes())
        self.assertEqual([i["subject"] for i in data["results"]], ["P1"])
        self.assertEqual([r["record"] for r in data["issues"][0]["evidence"]], [2, 5])
        self.assertEqual(
            [r["record"] for i in data["excluded"] for r in i["evidence"] if r["source"] == "promises"],
            [2, 3, 4],
        )
        html = (first / "review.html").read_text(encoding="utf-8")
        for n in (2, 3, 4):
            self.assertIn(f"promises.csv · Record {n}", html)
        self.receipts.write_bytes(original)
        after = self.save_purchase(self.save_purchase(first))
        self.assertIn(
            {"subject": "R1", "code": "duplicate_receipt"},
            json.loads((after / "changes.json").read_bytes())["unverified"],
        )

    def test_missing_or_unassigned_receipt_is_not_a_verified_correction(self):
        original = self.receipts.read_bytes()
        before = self.purchase(original)
        for replacement in (b"R3,", b"R3,typo", b"R4,P1"):
            with self.subTest(replacement=replacement):
                # R3 carried five of eleven pieces. Its disappearance alone cannot prove a fix.
                raw = original.replace(b"R3,P1,5", replacement + b",4")
                changes = compare(before, self.purchase(raw))
                self.assertFalse(changes["cleared"])
                self.assertEqual(changes["unverified"], [{"subject": "P1", "code": "over_receipt"}])
        deleted = original.split(b"R3,P1")[0]
        self.assertFalse(compare(before, self.purchase(deleted))["cleared"])
        corrected = original.replace(b"R3,P1,5", b"R3,P1,4")
        changes = compare(before, self.purchase(corrected))
        self.assertEqual(changes["cleared"], [{"subject": "P1", "code": "over_receipt"}])

    def test_source_problem_moves_between_physical_locations(self):
        raw = self.receipts.read_bytes().replace(b"R3,P1,5", b"R3,P1,4")
        before = self.purchase(raw.replace(b"R1,X,4", b"R1,X,?"))
        after = self.purchase(raw.replace(b"R2,P1,6", b"R2,P1,?"))
        changes = compare(before, after)
        self.assertFalse(changes["unchanged"])
        self.assertFalse(changes["cleared"])
        self.assertEqual([i["code"] for i in changes["unverified"]], ["invalid_value"])
        self.assertEqual([i["code"] for i in changes["new"]], ["invalid_value"])

    def test_scope_compares_json_types(self):
        table = read_csv(self.folder / "lines.csv", "orders", ("line", "ordered", "qty", "state"))
        original = Report("usage", [table], packet="shift", settings={"subset": True})
        changed = Report("usage", [table], packet="shift", settings={"subset": 1})
        original.issue("check", "X", "Count", table.rows[0].ref("line"))
        changed.result("X", {"qty": 4}, table.rows[0].ref("line"))
        with self.assertRaisesRegex(ValueError, "scope"):
            compare(original.to_dict(), changed.to_dict())

    def test_unresolved_receipt_carries_through_successive_rescans(self):
        # P1 orders 5. There are 6 + 5. Removing the 5 leaves an excess of 1.
        # Changing 6 to 5 cannot prove what happened to the missing receipt.
        lines = self.folder / "lines.csv"
        lines.write_bytes(lines.read_bytes().replace(b",10,active", b",5,active"))
        original = self.receipts.read_bytes()

        def record(new, prior=None):
            self.receipts.write_bytes(new)
            review = inspect_purchases(self.folder, packet="P")
            return save_review(review, self.out, previous=prior)

        first = record(original)
        limited = original.split(b"R3,P1")[0]
        second = record(limited, first)
        # P1 still exceeds five. The absent contributor needs to remain
        # visible alongside that finding, even in a printed review.
        html = (second / "review.html").read_text(encoding="utf-8")
        self.assertIn('<body class="review unresolved">', html)
        self.assertIn("Assigned receipt · R3", html)
        self.assertNotIn("Assigned receipt · R2", html)
        third = record(limited.replace(b"R2,P1,6", b"R2,P1,5"), second)
        changes = json.loads((third / "changes.json").read_bytes())
        self.assertEqual(changes["cleared"], [])
        self.assertEqual(changes["unverified"], [{"subject": "P1", "code": "over_receipt"}])
        html = (third / "review.html").read_text(encoding="utf-8")
        self.assertIn("<h1>1 earlier finding remains unverified</h1>", html)
        self.assertIn("Assigned receipt · R3", html)
        self.assertNotIn("Assigned receipt · R2", html)
        final = record(original.replace(b"R2,P1,6", b"R2,P1,1").replace(b"R3,P1,5", b"R3,P1,4"), third)
        after = json.loads((final / "changes.json").read_bytes())
        self.assertEqual(after["cleared"], [{"subject": "P1", "code": "over_receipt"}])
        self.assertEqual(verify_history(final), [p.name for p in (final, third, second, first)])

    def test_purchasing_checks_require_positive_matching_witnesses(self):
        self.receipts.write_bytes(self.receipts.read_bytes().replace(b"R3,P1,5", b"R3,P1,4"))

        def snapshot():
            return inspect_purchases(self.folder, packet="history", as_of="2027-01-14").to_dict()

        for file, old, new, code in (
            ("lines", b",4,active", b",4,cancelled", "order_state"),
            ("lines", b"X,2027-01-01", b"X,2027-01-20", "later_order"),
            ("receipts", b"R1,X,4,2027-01-06,", b"R1,X,4,2027-01-06,2027-01-02", "before_arrival"),
            (
                "promises",
                b"X,2027-01-03,2027-01-07",
                b"X,2027-01-03,2027-01-08",
                "conflicting_confirmation",
            ),
        ):
            with self.subTest(code=code):
                path = self.folder / (file + ".csv")
                original = path.read_bytes()
                path.write_bytes(original.replace(old, new, 1))
                before = snapshot()
                path.write_bytes(original)
                if file == "receipts":
                    # Returning to an unknown clearance date alone is inconclusive.
                    self.assertFalse(compare(before, snapshot())["cleared"])
                    path.write_bytes(original.replace(old, old + b"2027-01-08"))
                changed = compare(before, snapshot())
                self.assertEqual(changed["cleared"], [{"subject": "X", "code": code}])
                path.write_bytes(original)

    def test_equal_python_values_with_different_json_types_are_visible(self):
        path = self.folder / "state.csv"
        path.write_bytes(b"state\n1\n")

        def snapshot(converter):
            table = read_csv(path, "state", ("state",), converters={"state": converter})
            return Report("flags", [table], packet="Q").to_dict()

        changed = compare(snapshot(int), snapshot(bool))
        (cell,) = changed["cells"]
        self.assertIs(type(cell["before"]["value"]), int)
        self.assertIs(type(cell["after"]["value"]), bool)

    def test_diagnostic_must_match_its_row_and_field(self):
        raw = self.receipts.read_bytes().replace(b"R1,X,4", b"R1,X,?")
        for bad in ({"start": 45, "end": 1}, {"record": 3, "start": 3, "end": 3}, {"field": "usable"}):
            data = self.purchase(raw)
            data["issues"][0]["location"].update(bad)
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_report(reseal(data))

    def test_dbf_stored_width_and_missing_file(self):
        path = self.folder / "stock.dbf"
        path.write_bytes(dbf())
        data = inspect_dbf(path, packet="B").to_dict()
        path.unlink()
        missing = inspect_dbf(path, packet="B").to_dict()
        self.assertFalse(compare(data, missing)["cleared"])
        table = data["sources"]["stock"]
        layout = table["profile"]["layout"]
        layout["QTY"]["width"] -= 4
        layout["LABEL"]["width"] += 4
        layout["LABEL"]["offset"] -= 4
        for row in table["rows"]:
            row["cells"]["label"]["details"]["offset"] -= 4
        with self.assertRaises(ValueError):
            validate_report(reseal(data))

    def test_complete_csv_needs_a_count_and_each_embedded_newline(self):
        source = ROOT / "examples/01-multiline-mismatch"
        initial = inspect_transfers(source).to_dict()
        for mistake in ("lost", "short", "gap"):
            data = deepcopy(initial)
            table = data["sources"]["transfers"]
            if mistake == "lost":
                table["profile"].pop("records_read")
                table["rows"].pop()
                data["issues"][0]["evidence"].pop()
            elif mistake == "short":
                table["rows"][0]["end"] = 2
                table["rows"][1].update(start=3, end=3)
            else:
                table["rows"][1].update(start=6, end=6)
            with self.subTest(mistake=mistake), self.assertRaises(ValueError):
                validate_report(reseal(data))

    def test_mapped_header_and_value_with_mixed_newlines(self):
        path = self.folder / "input.csv"
        path.write_bytes(b'"ID\r\nnumber",label\r\n07,"A\rB\nC\r\nD"\r\n')
        table = read_csv(
            path, "items", ("key", "name"), columns={"key": "ID\r\nnumber", "name": "label"}
        )
        self.assertEqual((table.rows[0].origin.start, table.rows[0].origin.end), (3, 6))
        validate_report(Report("items", [table]).to_dict())

    def test_dbf_layout_cannot_point_outside_the_record_or_overlap_fields(self):
        path = self.folder / "stock.dbf"
        path.write_bytes(dbf())
        for mistake in ("overlap", "outside"):
            data = inspect_dbf(path).to_dict()
            table = data["sources"]["stock"]
            profile = table["profile"]
            offset = 1 if mistake == "overlap" else profile["record_size"] + 1
            profile["layout"]["QTY"]["offset"] = offset
            for row in table["rows"]:
                row["cells"]["qty"]["details"]["offset"] = row["offset"] + offset
            with self.subTest(mistake=mistake), self.assertRaises(ValueError):
                validate_report(reseal(data))

    @unittest.skipUnless(find_spec("openpyxl"), "Requires workbook support")
    def test_unknown_numeric_identifier_cannot_borrow_text_identity(self):
        from openpyxl import Workbook

        path = self.folder / "transfer.xlsx"
        book = Workbook()
        self.addCleanup(book.close)
        sheet = book.active
        sheet.append(("movement", "leg", "part", "location", "qty", "label"))
        sheet.append(("7", "out", "P1", "A", 1, ""))
        sheet.append(("7", "in", "P1", "B", 1, ""))
        sheet.append((7, "out", "P2", "C", 2, ""))
        sheet["A4"].number_format = "0000"

        def snapshot():
            book.save(path)
            return inspect_workbook(path, sheets=["Sheet"], packet="store").to_dict()

        initial = snapshot()
        (issue,) = initial["issues"]
        self.assertEqual(issue["code"], "untrusted_cell")
        self.assertEqual([ref["record"] for ref in issue["evidence"]], [4])
        self.assertNotEqual(issue["subject"], "7")
        sheet["A4"] = "0007"
        updated = snapshot()
        self.assertEqual([r["subject"] for r in updated["results"]], ["7"])
        self.assertEqual(updated["issues"][0]["subject"], "0007")
        changes = compare(initial, updated)
        self.assertFalse(changes["cleared"])
        self.assertEqual(changes["unverified"][0]["code"], "untrusted_cell")

        duplicate = deepcopy(updated)
        src = duplicate["sources"]["Sheet"]
        src["profile"]["headers"]["qty"]["address"] = "F1"
        for row in src["rows"]:
            row["cells"]["qty"]["address"] = row["cells"]["label"]["address"]
        with self.assertRaises(ValueError):
            validate_report(reseal(duplicate))
