"""Reopen each portable local link and confirm the actual chain of evidence."""

import json
import unittest
from html.parser import HTMLParser
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory

from import_diagnostics import load_review, verify_history


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = {}

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            values = dict(attrs)
            self.links[values["data-case"]] = values["href"]


@unittest.skipUnless(find_spec("openpyxl"), "Install the xlsx extra for the complete walkthrough.")
class ShowcaseTests(unittest.TestCase):
    def test_standalone_walkthrough_and_immutable_revisions(self):
        from demo.showcase import build

        with TemporaryDirectory() as work:
            dest = Path(work) / "offline review"
            home = build(dest)
            self.assertEqual(home, dest / "index.html")
            with self.assertRaises(FileExistsError):
                build(dest)
            different = dest.rename(Path(work) / "portable")
            parser = Links()
            parser.feed((different / "index.html").read_text(encoding="utf-8"))
            results = {}
            chains = {}
            for key, url in parser.links.items():
                path = (different / url).resolve()
                self.assertEqual(path.name, "review.html")
                self.assertTrue(path.is_relative_to(different.resolve()))
                chains[key] = verify_history(path.parent)
                results[key] = load_review(path.parent)
                if key.endswith("-corrected"):
                    changes = json.loads((path.parent / "changes.json").read_bytes())
                    self.assertTrue(changes["cleared"], key)
                    self.assertFalse(changes["unverified"], key)
                    self.assertNotIn("pending_checks", changes, key)
            self.assertEqual(len(results), 16)
            self.assertEqual(len(set(parser.links.values())), 16)
            for case in ("transfer", "workbook", "legacy", "purchasing", "reconciliation"):
                before, after = case, case + "-corrected"
                self.assertEqual(results[before]["status"], "review")
                self.assertEqual(results[after]["status"], "ok")
                self.assertEqual(chains[after][-1], chains[before][0])
            for case in ("legacy", "workbook"):
                orig = results[case]["results"][0]
                corrected = results[case + "-corrected"]["results"]
                self.assertEqual(orig["subject"], "7")
                self.assertIn(orig, corrected)
            self.assertEqual(chains["reconciliation-corrected"][1], chains["journal"][0])
            self.assertEqual(results["missing"]["summary"]["coverage"], "snapshot_only")
            self.assertEqual(results["damaged"]["status"], "incomplete")
            self.assertEqual(results["quoted"]["results"][0]["values"]["part"], "0007,XL")
            self.assertEqual(results["engineering"]["issues"][0]["code"], "duplicate_slot")
            self.assertTrue(results["mixed"]["results"])
            self.assertTrue(results["mixed"]["issues"])
