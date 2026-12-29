"""Operator-facing evidence is readable without JavaScript and inert as HTML."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from import_diagnostics import inspect_transfers

ROOT = Path(__file__).resolve().parents[1]


class RenderTests(unittest.TestCase):
    def render(self, packet):
        from import_diagnostics.render import render_review

        return render_review(inspect_transfers(packet).to_dict(), {"previous": None, "note": ""})

    def test_both_legs_before_drilling_down(self):
        html = self.render(ROOT / "examples/01-multiline-mismatch")
        for text in (
            "0007",
            "Record 2",
            "Lines 2–3",
            "Record 3",
            "Line 4",
            "Quantity mismatch",
            "Hinge, left\nzinc",
            "transfers.csv",
            'href="report.json"',
        ):
            self.assertIn(text, html)

    def test_untrusted_text_and_empty_state(self):
        with TemporaryDirectory() as directory:
            file = Path(directory) / "transfers.csv"
            header = "movement,leg,part,location,qty,label\n"
            file.write_text(header + "X,out,P,A,,</script><script>alert(1)</script>\n")
            html = self.render(directory)
            self.assertNotIn("<script>alert", html)
            self.assertIn("&lt;script&gt;", html)
            self.assertIn("Blank", html)
            self.assertIn("Content-Security-Policy", html)
            self.assertNotIn(directory, html)
            file.write_text(header)
            self.assertIn("No data records", self.render(directory))
            file.unlink()
            self.assertIn("Coverage incomplete", self.render(directory))
