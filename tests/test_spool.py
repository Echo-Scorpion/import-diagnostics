"""The disk path must agree with the fixed references and publish only after EOF."""

import json
import unittest
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
HEADER = b"movement,leg,part,location,qty,label\n"


class SpoolTests(unittest.TestCase):
    def setUp(self):
        t = TemporaryDirectory(prefix="staging area ")
        self.addCleanup(t.cleanup)
        self.folder = Path(t.name)
        self.scratch = self.folder / "spool"
        self.scratch.mkdir()
        self.path = self.folder / "transfers.csv"

    def run_spool(self, packet, stream=None):
        from import_diagnostics import stage_transfers

        output = stream if stream is not None else BytesIO()
        with stage_transfers(packet, scratch=self.scratch) as store:
            counts = store.write_compact(output)
            self.assertEqual(store.rows, counts["records"])
        self.assertEqual(list(self.scratch.iterdir()), [])
        return json.loads(output.getvalue())

    def test_fixed_cases(self):
        for folder in sorted((ROOT / "examples").iterdir()):
            with self.subTest(folder=folder):
                answer = json.loads((ROOT / "expected" / (folder.name + ".json")).read_text())
                self.assertEqual(self.run_spool(folder), answer)

    def test_unsorted_repeated_and_oversized_group(self):
        total = 5000
        data = HEADER + b'0007,in,P,B,005,"two\nlines"\n'
        data += b"7,in,P,B,5,X\n" * total
        data += b"0007,out,P,A,5,T\n7,out,P,A,,empty\n"
        self.path.write_bytes(data)
        result = self.run_spool(self.folder)
        self.assertEqual(result["accepted"][0]["records"], [total + 3, 2])
        (issue,) = result["issues"]
        self.assertEqual((issue["movement"], issue["code"]), ("7", "invalid_quantity"))
        self.assertEqual(len(issue["rows"]), total + 1)
        self.assertEqual(issue["rows"][-1], {"record": total + 4, "start": total + 5, "end": total + 5})

    def test_selected_movement_uses_original_immutable_input(self):
        from import_diagnostics import stage_transfers

        raw = HEADER + ('å,in,P,B,005,"wrap\r\nhere"\nA,out,Q,A,1,Z\nå,out,P,A,6,C\n').encode()
        self.path.write_bytes(raw)
        with stage_transfers(self.folder, scratch=self.scratch) as store:
            self.path.write_bytes(HEADER)
            before = store.explain("å").to_dict()
            self.assertEqual(before["settings"]["movement"], "å")
            source = before["sources"]["transfers"]
            self.assertEqual(source["sha256"], sha256(raw).hexdigest())
            self.assertEqual([r["record"] for r in source["rows"]], [2, 4])
            self.assertEqual(source["rows"][0]["cells"]["qty"]["raw"], "005")
            self.assertEqual(source["rows"][1]["start"], 5)
            self.assertEqual(before["issues"][0]["code"], "quantity_mismatch")
            with self.assertRaises(KeyError):
                store.explain("other")

    def test_malformed_tail_and_broken_sink_leave_no_staging_files(self):
        valid = HEADER + b"M,out,P,A,1,X\nM,in,P,B,1,X\n"
        for suffix in (b'M,in,P,B,5,"oops\n', b"M,out,P,A\n", b"\xff"):
            self.path.write_bytes(valid + suffix)
            stream = BytesIO()
            with self.assertRaises(ValueError):
                self.run_spool(self.folder, stream)
            self.assertEqual(stream.getvalue(), b"")
            self.assertEqual(list(self.scratch.iterdir()), [])
        self.path.write_bytes(valid)

        class BrokenSink:
            def write(self, data):
                raise OSError("sink unavailable")

        with self.assertRaises(OSError):
            self.run_spool(self.folder, BrokenSink())
        self.assertEqual(list(self.scratch.iterdir()), [])
        self.assertEqual(self.run_spool(self.folder)["status"], "ok")
