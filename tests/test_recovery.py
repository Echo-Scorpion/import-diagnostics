"""Known-good prefix plus a damaged tail is never an accepted packet."""

import json
import unittest
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from import_diagnostics import inspect_transfers, stage_transfers

HEADER = b"movement,leg,part,location,qty,label\n"
LEG = b'M,out,P,A,5,"box\nwide"\nM,in,P,B,5,label\n'


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="recovery ")
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.path = self.folder / "transfers.csv"

    def test_100000_good_rows_before_an_unfinished_quote(self):
        from import_diagnostics import inspect_movement

        raw = HEADER + LEG + b"X,out,P,C,1,label\n" * 99_998
        broken = raw + b'M,in,P,B,5,"unfinished\nmore'
        self.path.write_bytes(broken)
        report = inspect_movement(self.folder, "M", scratch=self.folder).to_dict()
        self.assertEqual((report["status"], report["results"]), ("incomplete", []))
        self.assertEqual(report["summary"]["records_scanned"], 100_000)
        self.assertEqual(
            report["summary"]["last_reliable"], {"record": 100_001, "start": 100_002, "end": 100_002}
        )
        bad = report["issues"][0]["location"]
        self.assertEqual((bad["record"], bad["start"], bad["end"]), (100_002, 100_003, 100_004))
        source = report["sources"]["transfers"]
        self.assertEqual(source["sha256"], sha256(broken).hexdigest())
        self.assertEqual([r["record"] for r in source["rows"]], [2, 3])
        self.assertEqual(list(self.folder.iterdir()), [self.path])
        self.path.write_bytes(raw)
        fixed = inspect_movement(self.folder, "M", scratch=self.folder).to_dict()
        self.assertEqual(fixed["status"], "ok")
        self.assertEqual(fixed["settings"]["movement"], "M")
        self.assertEqual(fixed["results"][0]["values"]["records"], [2, 3])
        self.assertEqual(list(self.folder.iterdir()), [self.path])

    def test_decoding_fails_late_with_byte_offset_and_version(self):
        from import_diagnostics import inspect_movement

        original = HEADER + LEG + b"X,out,P,C,1,label\n" * 1_000
        raw = original + b"\xff" + b"Y,out,Z,X,1,trailing\n" * 1_000
        self.path.write_bytes(raw)
        data = inspect_movement(self.folder, "M").to_dict()
        self.assertEqual(data["status"], "incomplete")
        self.assertEqual(data["issues"][0]["location"]["offset"], len(original))
        self.assertEqual(data["sources"]["transfers"]["sha256"], sha256(raw).hexdigest())
        self.assertFalse(data["results"])

    def test_blank_identifiers_are_never_accepted_on_either_path(self):
        from app import review_packet

        for raw in (LEG.replace(b",P,", b",,"), LEG.replace(b"M,", b","), LEG.replace(b",A,", b", ,")):
            self.path.write_bytes(HEADER + raw)
            direct = review_packet(self.folder)
            stream = BytesIO()
            with stage_transfers(self.folder) as spool:
                spool.write_compact(stream)
            self.assertEqual(json.loads(stream.getvalue()), direct)
            self.assertEqual(direct["accepted"], [])
            self.assertEqual(direct["issues"][0]["code"], "blank_identifier")
            self.assertEqual(inspect_transfers(self.folder).issues[0]["code"], "blank_identifier")
