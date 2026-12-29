"""Black-box and pure decision checks. Derivations are local to the cases."""

import csv
import json
import subprocess
import sys
import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from prototype.table_evidence import read_table

ROOT = Path(__file__).resolve().parents[1]
HEADER = "movement,leg,part,location,qty,label\n"
SCHEMA = dict.fromkeys(HEADER.strip().split(","), str)


class TransferTests(unittest.TestCase):
    def run_packet(self, contents):
        with TemporaryDirectory(prefix="independent transfer ") as directory:
            p = Path(directory) / "transfers.csv"
            original = contents.encode() if isinstance(contents, str) else contents
            p.write_bytes(original)
            result = subprocess.run(
                [sys.executable, str(ROOT / "app.py"), directory],
                cwd=directory,
                capture_output=True,
                timeout=30,
            )
            self.assertEqual(p.read_bytes(), original)
            self.assertEqual(list(p.parent.iterdir()), [p])
            return result

    def test_padded_reversed_pair_survives_unrelated_blank(self):
        # Record 2 occupies two lines. The valid outgoing record is fourth,
        # so role order is [4, 2]. Blank belongs only to the other movement.
        data = HEADER + (
            '0007,in,"0007,XL",B,005,"zinc\nfinish"\n'
            '7,out,"0007,XL",B,,Hinge\n'
            '0007,out,"0007,XL",A,5,Hinge\n'
            '7,in,"0007,XL",A,5,Hinge\n'
        )
        result = self.run_packet(data)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            json.loads(result.stdout),
            {
                "status": "review",
                "accepted": [
                    {
                        "movement": "0007",
                        "part": "0007,XL",
                        "source": "A",
                        "destination": "B",
                        "qty": 5,
                        "records": [4, 2],
                    }
                ],
                "issues": [
                    {
                        "movement": "7",
                        "code": "invalid_quantity",
                        "rows": [
                            {"record": 3, "start": 4, "end": 4},
                            {"record": 5, "start": 6, "end": 6},
                        ],
                    }
                ],
            },
        )

    def test_movement_is_not_a_unique_key(self):
        path = ROOT / "examples/09-quoted-id/transfers.csv"
        wrong = read_table(path, SCHEMA, unique=("movement",))
        self.assertEqual([i.code for i in wrong.issues], ["duplicate_key"])
        self.assertEqual([s.record for s in wrong.issues[0].sources], [2, 3])
        self.assertFalse(wrong.rows)
        correct = read_table(path, SCHEMA)
        self.assertEqual([r.raw["qty"] for r in correct.rows], ["005", "5"])

    def test_complete_group_precedence_and_first_seen_order(self):
        from import_diagnostics import review_transfers
        from prototype.table_evidence import Origin, Row

        inputs = [
            ("z", "out", "a", "A", "1"),
            ("q", "in", "x", "A", "0007"),
            ("a", "out", "a", "A", "4"),
            ("x", "out", "e", "X", "1"),
            ("a", "in", "b", "A", "5"),  # part before location and count
            ("z", "out", "b", "A", "3"),
            ("z", "in", "b", "B", "0"),  # bad count beats third leg
            ("x", "in", "e", "Y", "1"),
            ("q", "out", "x", "B", "7"),
        ]
        rows = [
            Row(dict(zip(SCHEMA, (*values, ""))), {}, Origin("x", n, n, n))
            for n, values in enumerate(inputs, 2)
        ]
        result = review_transfers(iter(rows))
        self.assertEqual(
            [(i["movement"], i["code"]) for i in result["issues"]],
            [("z", "invalid_quantity"), ("a", "part_mismatch")],
        )
        self.assertEqual([r["record"] for r in result["issues"][0]["rows"]], [2, 7, 8])
        self.assertEqual([a["records"] for a in result["accepted"]], [[10, 3], [5, 9]])

    def test_only_ascii_positive_integral_counts(self):
        from import_diagnostics.transfers import canonical_count

        for value in ("", "000", "4\n", "５", "5.0", "+5", " 5", "5_0", "-3"):
            with self.subTest(value=value):
                self.assertIsNone(canonical_count(value))
        self.assertEqual(canonical_count("0" * 5000 + "9"), "9")

    def test_significant_digit_boundary_keeps_both_legs_and_other_valid_results(self):
        from import_diagnostics import inspect_transfers, stage_transfers, validate_report

        limit = sys.get_int_max_str_digits()
        if not limit or limit + 1 > csv.field_size_limit() or limit > 100_000:
            self.skipTest("The active integer ceiling is outside this CSV test")
        maximum = "1" * limit
        oversized = maximum + "1"
        # X agrees but its numeric answer cannot be represented. Y disagrees
        # as text after padding removal. Z has exactly the allowed digits.
        raw = HEADER + (
            f'X,out,P,A,{oversized},"two\nlines"\nX,in,P,B,{oversized},short\n'
            f"Y,out,P,A,{oversized},a\nY,in,P,B,1,b\n"
            f"Z,out,P,A,0{maximum},a\nZ,in,P,B,{maximum},b\n"
        )
        result = self.run_packet(raw)
        self.assertEqual(result.returncode, 0, result.stderr)
        compact = json.loads(result.stdout)
        self.assertEqual(
            [item["code"] for item in compact["issues"]], ["quantity_limit", "quantity_mismatch"]
        )
        self.assertEqual(
            compact["issues"][0]["rows"],
            [
                {"record": 2, "start": 2, "end": 3},
                {"record": 3, "start": 4, "end": 4},
            ],
        )
        self.assertEqual([(i["movement"], str(i["qty"])) for i in compact["accepted"]], [("Z", maximum)])
        with TemporaryDirectory() as work:
            path = Path(work) / "transfers.csv"
            path.write_bytes(raw.encode())
            rich = inspect_transfers(work).to_dict()
            validate_report(rich)
            self.assertEqual(
                [item["code"] for item in rich["issues"]], ["quantity_limit", "quantity_mismatch"]
            )
            self.assertEqual([r["record"] for r in rich["issues"][0]["evidence"]], [2, 3])
            self.assertEqual([r["values"] for r in rich["results"]], compact["accepted"])
            self.assertEqual(rich["sources"]["transfers"]["rows"][0]["cells"]["qty"]["raw"], oversized)
            with stage_transfers(work) as spool:
                stream = BytesIO()
                spool.write_compact(stream)
                self.assertEqual(json.loads(stream.getvalue()), compact)
                self.assertEqual(spool.explain("X").issues, [rich["issues"][0]])
            self.assertEqual(path.read_bytes(), raw.encode())
            self.assertEqual(sys.get_int_max_str_digits(), limit)

    def test_structural_errors_suppress_provisional_success(self):
        good = HEADER + "1,out,X,A,5,T\n1,in,X,B,5,T\n"
        for contents, clue in (
            ("", b"header"),
            (HEADER.replace("label", "qty"), b"header"),
            (good + "1,in,X,A,1\n", b"record 4"),
            (good + '1,out,X,A,1,"bad\nline', b"lines 4-5"),
            (good.encode() + b"\xff", b"transfers.csv"),
        ):
            with self.subTest(clue=clue):
                r = self.run_packet(contents)
                self.assertNotEqual(r.returncode, 0)
                self.assertEqual(r.stdout, b"")
                self.assertIn(clue, r.stderr)
                self.assertNotIn(b"Traceback", r.stderr)

    def test_unicode_bom_crlf_and_reordered_columns(self):
        src = '\ufeffleg,qty,location,part,movement,label\r\nin,1,B,é,Å,"a\r\nb"\r\nout,2,A,é,Å,c\r\n'
        result = self.run_packet(src)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(
            json.loads(result.stdout.decode("utf-8"))["issues"],
            [
                {
                    "movement": "Å",
                    "code": "quantity_mismatch",
                    "rows": [
                        {"record": 2, "start": 2, "end": 3},
                        {"record": 3, "start": 4, "end": 4},
                    ],
                }
            ],
        )
