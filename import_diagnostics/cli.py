"""Inspect local exports without changing the input files or posting transactions."""

import argparse
import json
import sqlite3
import sys
from pathlib import Path

from .history import save_review, verify_history
from .legacy import inspect_dbf
from .purchasing import inspect_purchases
from .reconciliation import inspect_reconciliation
from .spool import inspect_movement, stage_transfers
from .transfer_review import inspect_transfers
from .workbook import inspect_workbook


def _parser():
    parser = argparse.ArgumentParser(prog="import-diagnostics", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    review = argparse.ArgumentParser(add_help=False)
    review.add_argument(
        "--out", "--output", type=Path, help="Directory for immutable HTML and JSON reviews."
    )
    review.add_argument(
        "--packet", default="", help="Stable local packet ID for cross-revision comparisons."
    )
    review.add_argument(
        "--previous", type=Path, help="Previous bundle directory in the same output folder."
    )
    review.add_argument(
        "--note", default="", help="Optional review or correction note saved with the bundle."
    )
    csv = argparse.ArgumentParser(add_help=False)
    csv.add_argument("path", type=Path, help="Directory containing transfers.csv.")
    csv.add_argument("--encoding", default="utf-8-sig")
    csv.add_argument("--delimiter", default=",")
    csv.add_argument("--columns", type=Path, help="JSON map from canonical names to source headers.")
    csv.add_argument("--scratch", type=Path, help="Existing directory for temporary local spooling.")
    sub.add_parser(
        "compact", parents=[csv], help="Stream the compact transfer contract via a local spool."
    )
    transfer = sub.add_parser(
        "transfers", parents=[review, csv], help="Explain transfer groups from CSV."
    )
    transfer.add_argument("--movement", help="Spool once and explain just this exact movement ID.")
    tables = argparse.ArgumentParser(add_help=False)
    tables.add_argument("path", type=Path, help="Directory containing the related CSV exports.")
    tables.add_argument("--profiles", type=Path, help="JSON reading settings keyed by table role.")
    orders = sub.add_parser(
        "purchasing", parents=[review, tables], help="Check orders, receipts and promises."
    )
    orders.add_argument("--as-of", help="Inclusive cutoff date YYYY-MM-DD.")
    ledger = sub.add_parser(
        "reconcile", parents=[review, tables], help="Compare journals and closing balances."
    )
    ledger.add_argument("--cutoff", required=True, help="Inclusive UTC cutoff YYYY-MM-DDThh:mm:ssZ.")
    ledger.add_argument(
        "--observed",
        choices=["complete", "partial"],
        required=True,
        help="Declare coverage before treating an absent closing balance as zero.",
    )
    book = sub.add_parser(
        "workbook", parents=[review], help="Explain movements across selected XLSX sheets."
    )
    book.add_argument("path", type=Path)
    book.add_argument(
        "--sheet", action="append", required=True, help="Exact sheet name. Repeat in reading order."
    )
    book.add_argument("--header-row", default=1, type=int)
    book.add_argument("--formula", choices=["reject", "cached"], default="reject")
    mapping = book.add_mutually_exclusive_group()
    mapping.add_argument("--columns", type=Path, help="JSON map of named headers.")
    mapping.add_argument("--positions", type=Path, help="JSON map of explicit column letters.")
    legacy = sub.add_parser("dbf", parents=[review], help="Read a dBASE III transfer export.")
    legacy.add_argument("path", type=Path)
    legacy.add_argument("--encoding")
    legacy.add_argument("--columns", type=Path)
    check = sub.add_parser("check-review", help="Check a bundle and all its local predecessors.")
    check.add_argument("path", type=Path)
    demo = sub.add_parser("demo", help="Generate a fictional mismatch and its verified correction.")
    demo.add_argument(
        "path", type=Path, help="Destination for fictional inputs and offline review bundles."
    )
    return parser


def _mapping(path, *, profiles=False):
    if path is None:
        return None
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError("Supply a JSON object.")
    if profiles:
        for profile in data.values():
            if not isinstance(profile, dict) or set(profile) - {"delimiter", "encoding", "columns"}:
                raise ValueError("Use only delimiter, encoding and columns in reading profiles.")
            for name, item in profile.items():
                if name == "columns":
                    if not isinstance(item, dict) or not all(isinstance(v, str) for v in item.values()):
                        raise ValueError("Column maps must contain strings.")
                elif not isinstance(item, str):
                    raise ValueError("Use strings for encoding and delimiter.")
    elif not all(isinstance(v, str) for v in data.values()):
        raise ValueError("Column maps must contain strings.")
    return data


def _print(data):
    sys.stdout.buffer.write((json.dumps(data, ensure_ascii=False, allow_nan=False) + "\n").encode())


def _demo(root):
    original = (
        b"movement,leg,part,location,qty,label\n"
        b'0007,out,00-9,A,5,"Hinge, left\nzinc"\n'
        b"0007,in,00-9,B,4,Hinge\n"
    )
    prior = None
    links = {}
    for name, contents in (("review", original), ("corrected", original.replace(b",4,", b",5,"))):
        folder = root / "inputs" / name
        folder.mkdir(parents=True, exist_ok=True)
        source = folder / "transfers.csv"
        try:
            with source.open("xb") as stream:
                stream.write(contents)
        except FileExistsError:
            if source.read_bytes() != contents:
                raise ValueError("A demo input was edited. Choose a new destination.") from None
        report = inspect_transfers(folder, packet="Bin check")
        prior = save_review(
            report,
            root / "reports",
            previous=prior,
            note="The receiving slip confirms five hinges." if prior else "",
        )
        links[name] = (prior / "review.html").relative_to(root).as_posix()
    _print(links)


def _run(args):
    command = args.command
    if command == "demo":
        _demo(args.path)
        return 0
    if command == "check-review":
        _print({"status": "ok", "history": verify_history(args.path)})
        return 0
    if command != "compact":
        if args.out is None and (args.previous or args.note):
            raise ValueError("Use --out to record a note or link to a previous bundle.")
        if args.out and args.path.is_dir() and args.out.resolve().is_relative_to(args.path.resolve()):
            raise ValueError("Select a review directory outside the input packet.")
    if command in ("transfers", "compact"):
        profile = {
            "encoding": args.encoding,
            "delimiter": args.delimiter,
            "columns": _mapping(args.columns),
        }
        if command == "compact":
            with stage_transfers(args.path, scratch=args.scratch, **profile) as staged:
                staged.write_compact(sys.stdout.buffer)
            return 0
        if args.movement is not None:
            report = inspect_movement(
                args.path, args.movement, scratch=args.scratch, packet=args.packet, **profile
            )
        else:
            if args.scratch:
                raise ValueError("Use compact or --movement to select disk spooling.")
            report = inspect_transfers(args.path, packet=args.packet, **profile)
    elif command == "purchasing":
        report = inspect_purchases(
            args.path,
            packet=args.packet,
            as_of=args.as_of,
            profiles=_mapping(args.profiles, profiles=True),
        )
    elif command == "reconcile":
        report = inspect_reconciliation(
            args.path,
            packet=args.packet,
            cutoff=args.cutoff,
            observed_complete=args.observed == "complete",
            profiles=_mapping(args.profiles, profiles=True),
        )
    elif command == "workbook":
        report = inspect_workbook(
            args.path,
            sheets=args.sheet,
            packet=args.packet,
            header_row=args.header_row,
            formula=args.formula,
            positions=_mapping(args.positions),
            columns=_mapping(args.columns),
        )
    else:
        report = inspect_dbf(
            args.path, packet=args.packet, encoding=args.encoding, columns=_mapping(args.columns)
        )
    if args.out:
        folder = save_review(report, args.out, previous=args.previous, note=args.note)
        output = {
            "status": report.status,
            "bundle": folder.name,
            "review": folder.name + "/review.html",
            "report": folder.name + "/report.json",
        }
        if args.previous:
            changes = json.loads((folder / "changes.json").read_bytes())
            output["correction"] = {
                k: len(changes[k]) for k in ("cleared", "unverified", "new", "unchanged")
            }
            missing = [
                key for item in changes.get("pending_checks", []) for key in item["missing_checks"]
            ]
            if missing:
                output["missing_checks"] = missing
        _print(output)
    else:
        _print(report.to_dict())
    return 0 if report.complete else 2


def main(argv=None):
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        return _run(args)
    except (ValueError, OSError, RuntimeError, LookupError, sqlite3.Error) as error:
        parser.error(str(error))
