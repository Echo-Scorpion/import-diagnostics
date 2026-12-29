"""Copied to a disposable folder by check_dist.py. No source-tree imports."""

import json
import re
import subprocess
import sys
from contextlib import redirect_stdout
from importlib.metadata import distribution
from importlib.util import find_spec
from io import StringIO
from pathlib import Path

import import_diagnostics as library

CLI = Path(sys.executable).with_name(
    "import-diagnostics.exe" if sys.platform == "win32" else "import-diagnostics"
)


def run(*args):
    return subprocess.check_output(list(map(str, args)), timeout=90)


def invoke(*args):
    return json.loads(run(CLI, *args))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check_package_examples():
    """Execute only the two known examples shipped in the locally built artifact."""
    text = distribution("import-diagnostics").read_text("METADATA")
    snippets = re.findall(r"^```python\n(.*?)^```$", text, re.MULTILINE | re.DOTALL)
    require(len(snippets) == 2, "Missing examples from the installed description")
    run(sys.executable, "-I", "-m", "import_diagnostics", "demo", "my-review")
    for snippet, expected in zip(
        snippets,
        (
            ["0007 transfers.csv 2 5", "0007 transfers.csv 3 4"],
            [
                "{'record': 2, 'start': 2, 'end': 3} 0007 5 5 value",
                "{'record': 3, 'start': 4, 'end': 4} 0007 4 4 value",
            ],
        ),
        strict=True,
    ):
        with redirect_stdout(StringIO()) as result:
            exec(compile(snippet, "PACKAGE.md", "exec"), {})
        require(
            result.getvalue().splitlines() == expected, "Installed documentation does not match output"
        )


def test_portable_core():
    require(find_spec("openpyxl") is None, "Core environment has optional workbook dependencies")
    require(find_spec("prototype") is None, "Accidental access to project prototype")
    check_package_examples()
    demo = json.loads(run(sys.executable, "-I", "-m", "import_diagnostics", "demo", "my review"))
    before = Path("my review", demo["review"]).parent
    after = Path("my review", demo["corrected"]).parent
    before_text = (before / "review.html").read_text(encoding="utf-8")
    require(
        "Lines 2–3" in before_text and "Line 4" in before_text and "Search evidence" in before_text,
        "HTML lacks source information",
    )
    require(invoke("check-review", after)["history"] == [after.name, before.name], "History chain")
    require(library.load_review(before)["status"] == "review", "Missing original mismatch")
    require(library.load_review(after)["status"] == "ok", "Unconfirmed correction")
    cases = sorted(Path("examples").iterdir())
    require(len(cases) == 11, "Missing compact fixtures")
    for packet in cases:
        expected = json.loads((Path("expected") / (packet.name + ".json")).read_bytes())
        require(invoke("compact", packet) == expected, f"Compact mismatch for {packet.name}")
    orders = invoke("purchasing", "demo/purchasing", "--packet", "A", "--out", "orders")
    counts = json.loads(
        run(sys.executable, "-I", "demo/handoff.py", Path("orders", orders["bundle"]), "--line", "X")
    )
    require(counts["received"] == 4 and counts["clearance_unknown"] == 4, "Lost receipt")
    ledger = invoke(
        "reconcile",
        "demo/reconciliation",
        "--cutoff",
        "2027-01-14T10:00:00Z",
        "--observed",
        "complete",
        "--out",
        "ledger",
    )
    locations = json.loads(
        run(sys.executable, "-I", "demo/handoff.py", Path("ledger", ledger["bundle"]))
    )
    require(locations["balances"] == {"B": [6, 0], "C": [0, 6]}, "False closing match")


def test_exporters(fmt):
    run(sys.executable, "-I", "demo/exporters.py", fmt, "--format", fmt)
    cmd = ["workbook"] if fmt == "xlsx" else ["dbf"]
    options = ["--sheet", "Dispatch", "--sheet", "Receipt", "--header-row", "2"] if fmt == "xlsx" else []
    prior = None
    for state in ("original", "corrected"):
        path = Path(fmt, state, "stock." + fmt)
        args = cmd + [path, *options, "--out", "reports", "--packet", "B-" + fmt]
        if prior:
            args += ["--previous", prior]
        source = path.read_bytes()
        saved = invoke(*args)
        require(path.read_bytes() == source, "Input was modified")
        folder = Path("reports", saved["bundle"])
        data = library.load_review(folder)
        (other,) = (v for v in data["results"] if v["subject"] == "7")
        if state == "original":
            require(
                data["status"] == "review" and data["issues"][0]["code"] == "quantity_mismatch",
                "Missing disagreement",
            )
            index = library.EvidenceIndex(data)
            locations = [index.locate(r) for r in data["issues"][0]["evidence"]]
            if fmt == "xlsx":
                require(
                    [
                        (source["profile"]["sheet"], row["cells"]["qty"]["address"])
                        for source, row in locations
                    ]
                    == [("Dispatch", "E3"), ("Receipt", "E4")],
                    "Wrong spreadsheet coordinates",
                )
            else:
                require([r["record"] for _, r in locations] == [1, 4], "Lost deleted position")
            old_other = other
        else:
            require(data["status"] == "ok" and other == old_other, "Unexpected collateral change")
            require(library.verify_history(folder) == [folder.name, prior.name], "Missing parent review")
            require(
                len(json.loads((folder / "changes.json").read_bytes())["cells"]) == 1, "Wrong field diff"
            )
        prior = folder


if __name__ == "__main__":
    require(Path(library.__file__).resolve().is_relative_to(Path(sys.prefix).resolve()), "Wrong import")
    if sys.argv[1] == "core":
        test_portable_core()
        test_exporters("dbf")
    else:
        test_exporters("xlsx")
    print("Installed", sys.argv[1], "passed on", sys.version.split()[0], flush=True)
