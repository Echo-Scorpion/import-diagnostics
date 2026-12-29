"""Compatibility CLI for the original transfer contract. See SPEC.md."""

import argparse
import json
import sqlite3
import sys
from pathlib import Path

from import_diagnostics.transfers import FIELDS, review_transfers
from prototype.table_evidence import read_table


def review_packet(directory: Path) -> dict:
    # Conversion and uniqueness here would withhold unrelated movements.
    table = read_table(directory / "transfers.csv", dict.fromkeys(FIELDS, str))
    if table.issues:
        issue = table.issues[0]
        origin = issue.sources[0]
        raise ValueError(
            f"{origin.file}, record {origin.record}, lines {origin.start}-{origin.end} "
            f"({issue.code}) {issue.message}"
        )
    return review_transfers(table.rows)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    try:
        if (args.directory / "transfers.csv").stat().st_size >= 8 * 1024 * 1024:
            from import_diagnostics import stage_transfers

            with stage_transfers(args.directory) as staged:
                staged.write_compact(sys.stdout.buffer)
            return 0
        result = review_packet(args.directory)
        message = json.dumps(result, ensure_ascii=False)
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.error(f"Cannot review transfers.csv. {error}")
    sys.stdout.buffer.write((message + "\n").encode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
