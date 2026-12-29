"""Keep the local reader examples executable against the same fictional packets."""

import re
import subprocess
import sys
import unittest
from contextlib import chdir, redirect_stdout
from io import StringIO
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class GuideTests(unittest.TestCase):
    def test_readme_compact_output(self):
        doc = (ROOT / "README.md").read_text(encoding="utf-8")
        command = "python -m import_diagnostics compact examples/01-multiline-mismatch"
        self.assertIn(f"```sh\n{command}\n```", doc)
        (expected,) = re.findall(r"^```json\n(.*?)^```$", doc, re.MULTILINE | re.DOTALL)
        result = subprocess.run(
            [sys.executable, *command.split()[1:]], cwd=ROOT, capture_output=True, timeout=30, check=True
        )
        self.assertEqual(result.stdout, expected.encode("utf-8"))

    def test_guide_examples_run_from_checkout(self):
        for path, expected in (("README.md", 1), ("docs/format.md", 4)):
            doc = (ROOT / path).read_text(encoding="utf-8")
            blocks = re.findall(r"^```python\n(.*?)^```$", doc, re.MULTILINE | re.DOTALL)
            self.assertEqual(len(blocks), expected)
            for n, snippet in enumerate(blocks):
                with (
                    self.subTest(document=path, example=n),
                    chdir(ROOT),
                    redirect_stdout(StringIO()) as out,
                ):
                    exec(compile(snippet, path, "exec"), {})
                    if path == "README.md":
                        self.assertEqual(
                            out.getvalue().splitlines(),
                            ["out transfers.csv 2 2 3 5", "in transfers.csv 3 4 4 4"],
                        )

    def test_local_links(self):
        for name in (
            "README.md",
            "PACKAGE.md",
            "SPEC.md",
            "CONTRIBUTING.md",
            "SECURITY.md",
            "CODE_OF_CONDUCT.md",
            "THIRD_PARTY.md",
            "prototype/README.md",
            "docs/format.md",
            "docs/development.md",
            "docs/usage.md",
            ".github/PULL_REQUEST_TEMPLATE.md",
            ".github/ISSUE_TEMPLATE/bug.md",
            ".github/ISSUE_TEMPLATE/feature.md",
        ):
            path = ROOT / name
            for target in re.findall(r"\]\(([^)]+)\)", path.read_text(encoding="utf-8")):
                if target.startswith("https://"):
                    continue
                with self.subTest(source=name, link=target):
                    filename, _, anchor = target.partition("#")
                    destination = (path.parent / filename).resolve() if filename else path
                    self.assertTrue(destination.is_relative_to(ROOT) and destination.exists(), target)
                    if anchor:
                        text = destination.read_text(encoding="utf-8")
                        headings = re.findall(r"^#+ (.+)$", text, re.MULTILINE)
                        slugs = [re.sub(r"[^\w -]", "", h.lower()).replace(" ", "-") for h in headings]
                        self.assertIn(anchor, slugs)
