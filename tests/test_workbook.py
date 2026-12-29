"""Worksheet positions, ambiguous headers, typed cells and formula trust."""

import unittest
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree
from zipfile import ZipFile

from import_diagnostics.transfers import FIELDS

XLSX = find_spec("openpyxl") is not None


@unittest.skipUnless(XLSX, "Install the xlsx extra for workbook checks.")
class WorkbookTests(unittest.TestCase):
    def setUp(self):
        from openpyxl import Workbook

        t = TemporaryDirectory(prefix="workbook evidence ")
        self.addCleanup(t.cleanup)
        self.path = Path(t.name) / "stores.xlsx"
        self.book = Workbook()
        self.addCleanup(self.book.close)
        self.out = self.book.active
        self.out.title = "Main store"
        self.ins = self.book.create_sheet("Line B")
        for sheet in (self.out, self.ins):
            sheet.merge_cells("A1:F1")
            sheet["A1"] = "Transfer register"
            sheet.append(FIELDS)
        self.out.append(("0007", "out", "0007,XL", "A", "005", "hinge\nboxed"))
        self.ins.append(("0007", "in", "0007,XL", "B", 4, None))

    def review(self, *, cache=None, **settings):
        from import_diagnostics import inspect_workbook

        self.book.save(self.path)
        if cache is not None:
            # openpyxl writes no calculated value. Supply a fictional cached
            # value directly in the fixture to simulate a stale exporter.
            with ZipFile(self.path) as archive:
                contents = {n: archive.read(n) for n in archive.namelist()}
            key = "xl/worksheets/sheet2.xml"
            # XML writers may serialize an empty cache as <v/> or <v></v>.
            sheet = ElementTree.fromstring(contents[key])
            formula = sheet.find(".//{*}c[@r='E3']")
            self.assertIsNotNone(formula)
            self.assertEqual(formula.findtext("{*}f"), "2+3")
            value = formula.find("{*}v")
            self.assertIsNotNone(value)
            self.assertFalse(value.text)
            value.text = str(cache)
            contents[key] = ElementTree.tostring(sheet, encoding="utf-8")
            with ZipFile(self.path, "w") as archive:
                for key, data in contents.items():
                    archive.writestr(key, data)
        before = self.path.read_bytes()
        result = inspect_workbook(
            self.path, sheets=["Main store", "Line B"], header_row=2, **settings
        ).to_dict()
        self.assertEqual(self.path.read_bytes(), before)
        return result

    def test_group_across_sheets_with_exact_cell_locations(self):
        data = self.review()
        (issue,) = data["issues"]
        self.assertEqual(issue["code"], "quantity_mismatch")
        self.assertEqual(
            [(r["source"], r["record"], r["fields"]) for r in issue["evidence"]],
            [("Main store", 3, ["qty"]), ("Line B", 3, ["qty"])],
        )
        out, incoming = data["sources"].values()
        self.assertEqual(out["sha256"], incoming["sha256"])
        self.assertEqual(out["profile"]["merged"], ["A1:F1"])
        self.assertEqual(out["rows"][0]["cells"]["qty"]["raw"], "005")
        self.assertEqual(incoming["rows"][0]["cells"]["qty"]["address"], "E3")
        self.assertNotIn("start", out["rows"][0])
        self.assertEqual(incoming["rows"][0]["cells"]["label"]["state"], "blank")

    def test_reference_must_match_the_mapped_column_on_the_selected_sheet(self):
        from import_diagnostics import validate_report
        from tests.test_contract import reseal

        data = self.review()
        data["sources"]["Line B"]["rows"][0]["cells"]["qty"]["address"] = "A3"
        with self.assertRaises(ValueError):
            validate_report(reseal(data))

    def test_formulas_require_opt_in_and_a_cache(self):
        self.ins["E3"] = "=2+3"
        data = self.review(cache=5)
        self.assertEqual(data["issues"][0]["code"], "untrusted_cell")
        self.assertFalse(data["results"])
        cell = data["sources"]["Line B"]["rows"][0]["cells"]["qty"]
        self.assertEqual((cell["raw"], cell["details"]["cached"]), ("=2+3", 5))
        self.assertFalse(self.review(formula="cached")["results"])
        self.assertEqual(self.review(cache=5, formula="cached")["status"], "ok")
        # The actual formula says 5. We expressly test *stored* 4, never recalculate.
        stale = self.review(cache=4, formula="cached")
        self.assertEqual(stale["issues"][0]["code"], "quantity_mismatch")
        cell = stale["sources"]["Line B"]["rows"][0]["cells"]["qty"]
        self.assertEqual((cell["value"], cell["details"]["freshness"]), (4, "unknown"))
        self.assertFalse(self.review(cache=0, formula="cached")["results"])

    def test_display_format_cannot_create_an_identifier(self):
        self.ins["E3"] = 5
        self.ins["C3"] = 7
        self.ins["C3"].number_format = "0000"
        data = self.review()
        self.assertFalse(data["results"])
        cell = data["sources"]["Line B"]["rows"][0]["cells"]["part"]
        self.assertEqual((cell["raw"], cell["state"]), ("7", "untrusted"))
        self.assertEqual(cell["details"]["number_format"], "0000")

    def test_no_merged_data_fill_or_error_coercion(self):
        self.ins.merge_cells("D3:E3")
        result = self.review()
        self.assertFalse(result["results"])
        cell = result["sources"]["Line B"]["rows"][0]["cells"]["qty"]
        self.assertEqual((cell["state"], cell["details"]["merged"]), ("untrusted", "D3:E3"))
        self.ins.unmerge_cells("D3:E3")
        self.ins["E3"] = "#DIV/0!"
        cell = self.review()["sources"]["Line B"]["rows"][0]["cells"]["qty"]
        self.assertEqual(cell["state"], "error")

    def test_merged_header_requires_positions_and_preserves_anchor(self):
        for sheet in (self.out, self.ins):
            sheet.merge_cells("A2:B2")
            sheet["A2"] = "Movement / direction"
        self.assertEqual(self.review()["status"], "incomplete")
        data = self.review(positions=dict(zip(FIELDS, "ABCDEF")))
        self.assertEqual(data["issues"][0]["code"], "quantity_mismatch")
        col = data["sources"]["Line B"]["profile"]["headers"]["leg"]
        self.assertEqual((col["address"], col["anchor"], col["merged"]), ("B2", "A2", "A2:B2"))

    def test_malformed_and_missing_sheet(self):
        from import_diagnostics import read_xlsx

        self.path.write_bytes(b"not a workbook")
        self.assertFalse(read_xlsx(self.path, "table", FIELDS, sheet="A").complete)
        self.book.save(self.path)
        table = read_xlsx(self.path, "table", FIELDS, sheet="Gone")
        self.assertEqual(table.problems[0].code, "missing_sheet")
        self.assertFalse(table.complete)

    def test_unlabelled_data_requires_projection_and_style_alone_does_not(self):
        self.ins["E3"] = 5
        self.out["G3"].number_format = "000"
        self.assertEqual(self.review()["status"], "ok")
        self.out["G3"] = 0
        data = self.review()
        self.assertEqual(data["status"], "incomplete")
        self.assertFalse(data["results"])
        problem = data["sources"]["Main store"]["problems"][0]
        self.assertEqual((problem["code"], problem["address"]), ("header", "G3"))
        data = self.review(positions=dict(zip(FIELDS, "ABCDEF")))
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["sources"]["Main store"]["profile"]["positions"]["qty"], "E")

    def test_tiny_file_with_distant_cells_is_refused_before_expanding_a_rectangle(self):
        self.out["XFD200"] = "stray"
        data = self.review()
        self.assertEqual(data["status"], "incomplete")
        self.assertEqual(data["sources"]["Main store"]["problems"][0]["code"], "workbook_size")
        self.assertFalse(data["results"])

    def test_history_tracks_exact_cells_and_rejects_changed_mapping(self):
        from import_diagnostics import compare, inspect_workbook

        self.book.save(self.path)

        def snapshot(**kwargs):
            return inspect_workbook(
                self.path, sheets=["Main store", "Line B"], packet="Bins", header_row=2, **kwargs
            ).to_dict()

        before = snapshot()
        self.ins["E3"] = 5
        self.book.save(self.path)
        after = snapshot()
        diff = compare(before, after)
        (change,) = diff["cells"]
        self.assertEqual(
            (change["source"], change["before"]["address"], change["after"]["value"]),
            ("Line B", "E3", 5),
        )
        self.assertEqual(diff["cleared"][0]["subject"], "0007")
        switched = snapshot(positions=dict(zip(FIELDS, "ABCEDF")))
        with self.assertRaisesRegex(ValueError, "scope"):
            compare(after, switched)
