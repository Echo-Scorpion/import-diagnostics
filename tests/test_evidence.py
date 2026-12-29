"""Contracts shared by independent readers and reviewer tools."""

import csv
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory(prefix="csv evidence ")
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "labels.csv"

    def test_opt_in_count_conversion_preserves_blanks_padding_and_invalid_values(self):
        from import_diagnostics import positive_count, read_csv

        texts = ["0" * 4300 + "1", "", "000", "1.0", " 1", "+1", "５", "5_0"]
        self.path.write_bytes(("id,qty\n" + "".join("007," + t + "\n" for t in texts)).encode())
        table = read_csv(self.path, "counts", ("id", "qty"), converters={"qty": positive_count})
        self.assertTrue(table.complete)
        self.assertEqual([row.raw["qty"] for row in table.rows], texts)
        self.assertEqual([row.value("qty") for row in table.rows], [1] + [None] * 7)
        self.assertEqual(
            [row.cells["qty"].state for row in table.rows], ["value", "blank"] + ["invalid"] * 6
        )
        self.assertTrue(all(row.value("id") == "007" for row in table.rows))
        plain = read_csv(self.path, "counts", ("id", "qty"))
        self.assertEqual(plain.rows[0].value("qty"), texts[0])

    def test_csv_field_limit_has_a_record_and_never_certifies_a_partial_pair(self):
        from import_diagnostics import inspect_movement, inspect_transfers, validate_report

        limit = csv.field_size_limit()
        if not 128 <= limit <= 1_000_000:
            self.skipTest("Host has a nonstandard CSV field limit")
        path = self.path.with_name("transfers.csv")
        start = b'movement,leg,part,location,qty,label\r\n0007,out,P,A,1,"a\r\nb"\r\n0007,in,P,B,'
        for extra in (0, 1):
            # Exactly the configured field size works. One more character
            # fails at the next logical record after the multiline label.
            raw = start + b"0" * (limit - 1 + extra) + b"1,end\r\n"
            path.write_bytes(raw)
            for report in (inspect_transfers(path.parent), inspect_movement(path.parent, "0007")):
                data = report.to_dict()
                validate_report(data)
                if extra:
                    self.assertEqual((data["status"], data["results"]), ("incomplete", []))
                    problem = data["issues"][0]
                    self.assertEqual(problem["code"], "csv")
                    loc = problem["location"]
                    self.assertEqual((loc["record"], loc["start"], loc["end"]), (3, 4, 4))
                else:
                    self.assertEqual(data["status"], "ok")
                    self.assertEqual(data["results"][0]["values"]["qty"], 1)
            self.assertEqual(path.read_bytes(), raw)
            self.assertEqual(csv.field_size_limit(), limit)

    def test_mapped_fields_are_reversible(self):
        from import_diagnostics import Report, read_csv

        self.path.write_bytes(
            'Aantal;Titel;Nummer\r\n005;"Crème\r\nbrûlée";0007\r\n;B;7\r\n'.encode("cp1252")
        )
        table = read_csv(
            self.path,
            "orders",
            ("id", "qty", "label"),
            encoding="cp1252",
            delimiter=";",
            columns={"qty": "Aantal", "label": "Titel", "id": "Nummer"},
            converters={"qty": int},
        )
        self.assertTrue(table.complete)
        first, second = table.rows
        self.assertEqual(first.raw["id"], "0007")
        self.assertEqual((first.raw["qty"], first.value("qty")), ("005", 5))
        self.assertEqual(first.raw["label"], "Crème\r\nbrûlée")
        self.assertEqual((first.origin.record, first.origin.start, first.origin.end), (2, 2, 3))
        self.assertEqual((second.origin.record, second.origin.start), (3, 4))
        self.assertEqual(second.cells["qty"].state, "blank")
        report = Report("labels", [table])
        report.issue("needs_count", "7", "Check this count.", second.ref("order", "qty"))
        result = report.to_dict()
        self.assertEqual(result["status"], "review")
        self.assertEqual(result["sources"]["orders"]["file"], "labels.csv")
        self.assertEqual(result["issues"][0]["evidence"][0]["record"], 3)
        self.assertNotIn(str(self.path.parent), json.dumps(result))
        self.assertEqual(report.to_dict(), result)

    def test_no_false_complete_states(self):
        from import_diagnostics import read_csv

        def scan():
            return read_csv(self.path, "x", ("id", "qty"))

        self.assertEqual(scan().state, "missing")
        self.path.write_bytes(b"id,qty\n")
        empty = scan()
        self.assertTrue(empty.complete)
        self.assertEqual(len(empty.rows), 0)
        for text, code in [
            (b"id,id\n", "header"),
            (b"", "header"),
            (b"id,qty\n1\n", "column_count"),
            (b"id,qty\n1,\xff", "encoding"),
            (b'id,qty\n1,2\n3,"bad\nx', "csv"),
        ]:
            with self.subTest(code=code):
                self.path.write_bytes(text)
                table = scan()
                self.assertFalse(table.complete)
                self.assertEqual(table.problems[0].code, code)
                self.assertNotEqual(empty.digest, table.digest)
        self.assertEqual(len(table.rows), 1)
        self.assertEqual(
            (table.problems[0].record, table.problems[0].start, table.problems[0].end), (3, 3, 4)
        )

    def test_compact_and_explained_outputs_agree(self):
        from import_diagnostics import inspect_transfers

        for path in sorted((ROOT / "examples").iterdir()):
            with self.subTest(packet=path.name):
                report = inspect_transfers(path)
                result = report.to_dict()
                answer = json.loads((ROOT / "expected" / (path.name + ".json")).read_text())
                self.assertEqual(result["status"], answer["status"])
                self.assertEqual(
                    [f["code"] for f in result["issues"]], [x["code"] for x in answer["issues"]]
                )
                self.assertEqual([d["values"] for d in result["results"]], answer["accepted"])
                refs = [e for item in result["issues"] + result["results"] for e in item["evidence"]]
                self.assertEqual(
                    sorted(r["record"] for r in refs),
                    [r["record"] for r in result["sources"]["transfers"]["rows"]],
                )

    def test_bad_tail_never_certifies_an_earlier_pair(self):
        from import_diagnostics import inspect_transfers

        path = self.path.parent / "transfers.csv"
        path.write_bytes(
            (ROOT / "examples/02-reversed-legs/transfers.csv").read_bytes()
            + b'0007,out,00-9,A,5,"unfinished\nmore'
        )
        report = inspect_transfers(path.parent).to_dict()
        self.assertEqual(report["status"], "incomplete")
        self.assertEqual(report["results"], [])
        self.assertEqual(report["issues"][0]["code"], "csv")
        self.assertEqual(len(report["sources"]["transfers"]["rows"]), 2)
