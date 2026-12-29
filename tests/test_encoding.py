"""A decoder that returns characters is not evidence that two exports agree."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from import_diagnostics import inspect_transfers, read_csv, stage_transfers

HEADER = b"movement,leg,part,location,qty,label\n"


class EncodingTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "transfers.csv"

    def test_mixed_western_bytes_never_silently_pass(self):
        raw = HEADER + b"M,out,P,A,5,Caf\xe9\nM,in,P,B,5,Caf\xc3\xa9\n"
        self.path.write_bytes(raw)
        utf = inspect_transfers(self.path.parent)
        self.assertEqual(utf.status, "incomplete")
        western = inspect_transfers(self.path.parent, encoding="windows-1252")
        self.assertEqual(western.status, "incomplete")
        self.assertEqual(western.issues[0]["code"], "ambiguous_encoding")
        self.assertEqual(western.issues[0]["location"]["offset"], raw.index(b"\xc3"))
        self.assertFalse(western.results)
        with self.assertRaisesRegex(ValueError, "ambiguous_encoding"):
            with stage_transfers(self.path.parent, encoding="cp1252"):
                self.fail("A mixed file cannot produce staged results.")

    def test_selected_western_encoding_and_utf8_are_consistent(self):
        for codec in ("cp1252", "utf-8-sig", "utf-16"):
            with self.subTest(codec=codec):
                raw = HEADER.decode() + "M,out,É,A,5,Café\nM,in,É,B,5,Café\n"
                self.path.write_bytes(raw.encode(codec))
                small = inspect_transfers(self.path.parent, encoding=codec)
                self.assertEqual(small.status, "ok")
                with stage_transfers(self.path.parent, encoding=codec) as spool:
                    self.assertEqual(spool.explain("M").results, small.results)

    def test_spool_detects_ambiguous_sequence_even_at_block_boundary(self):
        prefix = HEADER + b"M,out,P,A,5,\xe9"
        raw = prefix + b"a" * (8191 - len(prefix)) + b"\xc2\xa3\nM,in,P,B,5,Z\n"
        self.path.write_bytes(raw)
        with self.assertRaisesRegex(ValueError, "8191"):
            with stage_transfers(self.path.parent, encoding="latin-1"):
                self.fail("The two halves of a multibyte sequence were overlooked.")

    def test_invalid_and_truncated_encoding_has_a_byte_location(self):
        for raw in (b"id\n1\n\xf0\x9f", b"id\n1\n\xef\xbb\xbf2"):
            self.path.write_bytes(raw)
            scan = read_csv(self.path, "items", ["id"])
            self.assertFalse(scan.complete)
            self.assertEqual(scan.problems[0].offset, 5)

    def test_utf16_without_bom_reports_a_decoding_error(self):
        self.path.write_bytes(b"id,qty\nA,5\n")
        scan = read_csv(self.path, "lines", ["id", "qty"], encoding="utf-16")
        self.assertFalse(scan.complete)
        self.assertEqual(scan.problems[0].code, "encoding")
