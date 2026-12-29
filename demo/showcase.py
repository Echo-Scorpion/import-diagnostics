"""Build a portable directory of verified, fictional reviews from the checkout."""

import argparse
from importlib.resources import files
from pathlib import Path
from shutil import copyfile
from string import Template
from tempfile import TemporaryDirectory

from import_diagnostics import (
    inspect_dbf,
    inspect_purchases,
    inspect_reconciliation,
    inspect_transfers,
    inspect_workbook,
    save_review,
    verify_history,
)

from .exporters import dbf_bytes, workbook
from .slots import inspect_slots

HERE = Path(__file__).resolve().parent
EXAMPLES = HERE.parent / "examples"


def _generate(site, scratch):
    reports = site / "reports"
    paths = {}

    def save(case, report, previous=None, note=""):
        path = save_review(report, reports, previous=paths.get(previous), note=note)
        chain = verify_history(path)
        if previous and chain[1] != paths[previous].name:
            raise ValueError(f"Check the correction chain for {case}.")
        paths[case] = path

    def transfer():
        return inspect_transfers(scratch, packet="Hinge transfer")

    source = scratch / "transfers.csv"
    copyfile(EXAMPLES / "01-multiline-mismatch/transfers.csv", source)
    save("transfer", transfer())
    source.write_bytes(source.read_bytes().replace(b",4,", b",5,"))
    save("transfer-corrected", transfer(), "transfer", "The signed receiving slip confirms five hinges.")
    source.write_bytes(source.read_bytes() + b'0007,in,00-9,B,1,"unfinished\nexport')
    save("damaged", transfer())
    save("mixed", inspect_transfers(EXAMPLES / "08-mixed-results", packet="Mixed movements"))
    save("quoted", inspect_transfers(EXAMPLES / "09-quoted-id", packet="Quoted part number"))
    save("engineering", inspect_slots(HERE.parent / "prototype/examples/duplicate-slot"))

    for name in ("lines", "receipts", "promises"):
        copyfile(HERE / "purchasing" / f"{name}.csv", scratch / f"{name}.csv")

    def purchase():
        return inspect_purchases(scratch, packet="Receiving desk", as_of="2027-01-14")

    save("purchasing", purchase())
    receipts = scratch / "receipts.csv"
    corrected = (
        receipts.read_text().replace("01-06,\n", "01-06,2027-01-08\n").replace("R3,P1,5", "R3,P1,4")
    )
    receipts.write_text(corrected, newline="\n")
    save(
        "purchasing-corrected",
        purchase(),
        "purchasing",
        "R1 cleared on 8 January. The signed count for R3 was four.",
    )

    def reconcile():
        return inspect_reconciliation(
            scratch, cutoff="2027-01-14T10:00:00Z", observed_complete=True, packet="Bin comparison"
        )

    for name in ("opening", "source", "observed"):
        copyfile(HERE / "reconciliation" / f"{name}.csv", scratch / f"{name}.csv")
    save("missing", reconcile())
    copyfile(HERE / "reconciliation/target.csv", scratch / "target.csv")
    save("reconciliation", reconcile())
    copyfile(scratch / "source.csv", scratch / "target.csv")
    save(
        "journal",
        reconcile(),
        "reconciliation",
        "The destination in the target journal is now B. Check the closing export separately.",
    )
    closing = scratch / "observed.csv"
    closing.write_bytes(closing.read_bytes().replace(b",C,", b",B,") + b"0007,L1,C,0\n")
    save(
        "reconciliation-corrected",
        reconcile(),
        "journal",
        "The independent closing count confirms six in B and zero in C.",
    )

    for fixed in (False, True):
        directory = scratch / ("corrected" if fixed else "original")
        directory.mkdir()
        dbf, book = directory / "stock.dbf", directory / "stock.xlsx"
        dbf.write_bytes(dbf_bytes(fixed))
        workbook(book, fixed)
        for key, report in (
            ("legacy", inspect_dbf(dbf, packet="Legacy stock")),
            (
                "workbook",
                inspect_workbook(
                    book, sheets=["Dispatch", "Receipt"], header_row=2, packet="Sheet comparison"
                ),
            ),
        ):
            if fixed:
                save(
                    key + "-corrected",
                    report,
                    key,
                    "The receiving count for 0007 was five. Movement 7 is unchanged.",
                )
            else:
                save(key, report)

    addresses = {
        k.replace("-", "_"): (p / "review.html").relative_to(site).as_posix() for k, p in paths.items()
    }
    css = files("import_diagnostics").joinpath("assets", "review.css").read_text(encoding="utf-8")
    template = Template((HERE / "index.html").read_text(encoding="utf-8"))
    (site / "index.html").write_text(template.substitute(css=css, **addresses), encoding="utf-8")


def build(destination):
    """Write the entire walkthrough together. Never overwrite an earlier run."""
    destination = Path(destination)
    if destination.exists():
        raise FileExistsError("Choose an unused folder for the walkthrough.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as staging:
        site = Path(staging) / "site"
        site.mkdir()
        _generate(site, Path(staging))
        site.rename(destination)
    return destination / "index.html"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    try:
        print(build(parser.parse_args().directory))
    except (OSError, ImportError, ValueError) as error:
        parser.error(str(error))
