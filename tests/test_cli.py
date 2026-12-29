"""Real command boundaries. Relative summaries never leak an absolute source path."""

import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


class CommandTests(unittest.TestCase):
    def setUp(self):
        t = TemporaryDirectory(prefix="command review ")
        self.addCleanup(t.cleanup)
        self.folder = Path(t.name)
        self.output = self.folder / "review files"
        self.packet = self.folder / "import"
        shutil.copytree(ROOT / "examples/01-multiline-mismatch", self.packet)

    def invoke(self, *args, code=0):
        p = subprocess.run(
            [sys.executable, "-m", "import_diagnostics", *map(str, args)],
            cwd=ROOT,
            capture_output=True,
            timeout=60,
        )
        self.assertEqual(p.returncode, code, p.stderr)
        self.assertNotIn(b"Traceback", p.stderr)
        self.assertNotIn(str(self.folder), p.stdout.decode("utf-8"))
        return json.loads(p.stdout) if p.stdout else None

    def test_review_correct_recheck_and_reject_overwrite(self):
        args = ("transfers", self.packet, "--packet", "B-01", "--out", self.output)
        before = self.invoke(*args)
        first = self.output / before["bundle"]
        self.assertEqual(before["status"], "review")
        self.assertTrue((self.output / before["review"]).is_file())
        p = self.packet / "transfers.csv"
        p.write_bytes(p.read_bytes().replace(b",4,", b",5,"))
        after = self.invoke(*args, "--previous", first, "--note", "Two people confirmed 5")
        self.assertEqual(after["status"], "ok")
        self.assertEqual(after["correction"], {"cleared": 1, "unverified": 0, "new": 0, "unchanged": 0})
        second = self.output / after["bundle"]
        checked = self.invoke("check-review", second)
        self.assertEqual(checked["history"], [second.name, first.name])
        (first / "review.html").write_text("edited")
        self.assertIsNone(self.invoke("check-review", second, code=2))

    def test_empty_revision_warns_about_earlier_unverified_finding(self):
        args = ("transfers", self.packet, "--packet", "B-01", "--out", self.output)
        before = self.invoke(*args)
        source = self.packet / "transfers.csv"
        source.write_bytes(source.read_bytes().splitlines(keepends=True)[0])
        after = self.invoke(*args, "--previous", self.output / before["bundle"])
        self.assertEqual(after["status"], "ok")  # current packet is a valid header-only export
        self.assertEqual(after["correction"], {"cleared": 0, "unverified": 1, "new": 0, "unchanged": 0})
        html = (self.output / after["review"]).read_text(encoding="utf-8")
        self.assertIn("<h1>1 earlier finding remains unverified</h1>", html)
        self.assertIn('aria-pressed="true" aria-controls="changes"', html)
        self.assertIn("0007", html)

    def test_unrelated_followup_cannot_hide_missing_transfer(self):
        args = ("transfers", self.packet, "--packet", "B-02", "--out", self.output)
        first = self.invoke(*args)
        source = self.packet / "transfers.csv"
        original = source.read_bytes()
        corrected = original.replace(b",4,", b",5,")
        source.write_bytes(original.splitlines(keepends=True)[0])
        second = self.invoke(*args, "--previous", self.output / first["bundle"])
        # A valid 7 does not prove what happened to 0007.
        source.write_bytes(corrected.replace(b"0007", b"7"))
        third = self.invoke(*args, "--previous", self.output / second["bundle"])
        self.assertEqual(third["correction"], {"cleared": 0, "unverified": 1, "new": 0, "unchanged": 0})
        html = (self.output / third["review"]).read_text(encoding="utf-8")
        self.assertIn("<h1>1 earlier finding remains unverified</h1>", html)
        self.assertIn("Unverified</b> · 0007", html)
        source.write_bytes(corrected)
        final = self.invoke(*args, "--previous", self.output / third["bundle"])
        self.assertEqual(final["correction"], {"cleared": 1, "unverified": 0, "new": 0, "unchanged": 0})
        self.assertEqual(
            self.invoke("check-review", self.output / final["bundle"])["history"],
            [case["bundle"] for case in (final, third, second, first)],
        )

    def test_ongoing_excess_lists_the_missing_assignment(self):
        shutil.copytree(ROOT / "demo/purchasing", self.packet, dirs_exist_ok=True)
        orders = self.packet / "lines.csv"
        orders.write_bytes(orders.read_bytes().replace(b",10,active", b",5,active"))
        args = ("purchasing", self.packet, "--packet", "P", "--out", self.output)
        before = self.invoke(*args)
        source = self.packet / "receipts.csv"
        source.write_bytes(source.read_bytes().split(b"R3,P1")[0])
        after = self.invoke(*args, "--previous", self.output / before["bundle"])
        self.assertEqual(after["correction"]["unchanged"], 1)
        self.assertEqual(after["missing_checks"], [["assigned-receipt", "R3", "P1"]])

    def test_spooled_compact_and_detail(self):
        self.assertEqual(
            self.invoke("compact", self.packet),
            json.loads((ROOT / "expected/01-multiline-mismatch.json").read_bytes()),
        )
        selected = self.invoke("transfers", self.packet, "--movement", "0007")
        self.assertEqual(selected["settings"], {"movement": "0007"})
        self.assertIsNone(self.invoke("transfers", self.packet, "--movement", "7", code=2))

    def test_damaged_export_writes_an_incomplete_review(self):
        p = self.packet / "transfers.csv"
        p.write_bytes(p.read_bytes() + b'one,"broken')
        response = self.invoke("transfers", self.packet, "--out", self.output, code=2)
        self.assertEqual(response["status"], "incomplete")
        self.assertTrue((self.output / response["review"]).exists())
        self.assertIsNone(self.invoke("compact", self.packet, code=2))

    def test_two_other_workflows(self):
        p = self.invoke("purchasing", ROOT / "demo/purchasing", "--as-of", "2027-01-09")
        self.assertEqual(p["issues"][0]["code"], "over_receipt")
        r = self.invoke(
            "reconcile",
            ROOT / "demo/reconciliation",
            "--cutoff",
            "2027-01-14T10:00:00Z",
            "--observed",
            "complete",
        )
        self.assertEqual(r["summary"]["first_divergence"], "M2")

    def test_installed_demo_can_repeat_without_clobbering_exports(self):
        first = self.invoke("demo", self.output)
        self.assertTrue((self.output / first["review"]).exists())
        self.assertTrue((self.output / first["corrected"]).exists())
        self.assertEqual(self.invoke("demo", self.output), first)
        self.assertEqual(
            self.invoke("check-review", (self.output / first["corrected"]).parent)["status"], "ok"
        )
