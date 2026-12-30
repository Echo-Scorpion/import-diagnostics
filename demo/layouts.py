"""Read differently named transfer exports with a single set of business rules."""

import argparse
import json
from pathlib import Path

from import_diagnostics import explain_transfers, positive_count, read_csv

# A layout pairs a file with reading options. Unlisted headers keep their own names.
LAYOUTS = {
    "standard": ("transfers.csv", {}),
    "dock": ("dispatch.csv", {"delimiter": ";", "columns": {"movement": "Ticket", "qty": "Units"}}),
    "warehouse": (
        "warehouse.csv",
        {
            "encoding": "cp1252",
            "delimiter": ";",
            "columns": {"movement": "Job No", "part": "Product", "qty": "Cases", "label": "Note"},
        },
    ),
}
FIELDS = ("movement", "leg", "part", "location", "qty", "label")


def inspect_export(folder, layout):
    filename, options = LAYOUTS[layout]
    scan = read_csv(
        Path(folder) / filename, "transfers", FIELDS, converters={"qty": positive_count}, **options
    )
    return explain_transfers(scan)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("layout", choices=LAYOUTS)
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    report = inspect_export(args.folder, args.layout)
    print(json.dumps(report.to_dict(), indent=2))
    raise SystemExit(0 if report.complete else 2)
