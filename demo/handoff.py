"""Independent example consumers. Resolve saved evidence, never contact a live system."""

import argparse
import json
from pathlib import Path

from import_diagnostics import EvidenceIndex, load_review


def physical_receipts(data, line):
    """Recount the documented, pending and physical pieces from their receipt records."""
    index = EvidenceIndex(data)
    if data["workflow"] != "purchasing" or not data["complete"]:
        raise ValueError("A complete purchasing review is required.")
    results = [r for r in data["results"] if r["subject"] == line]
    if len(results) != 1:
        raise ValueError("No unambiguous result for this order.")
    (result,) = results
    seen = set()
    received = cleared = unknown = 0
    receipts, promises = [], []
    cutoff = data["settings"]["as_of"]
    for ref in result["evidence"]:
        _, row = index.locate(ref)
        cells = row["cells"]
        if cells["line"]["raw"] != line:
            raise ValueError("The receipt references a different order.")
        if ref["role"] == "confirmation":
            promises.append(row["record"])
        if ref["role"] != "receipt":
            continue
        identity = cells["receipt"]["raw"]
        if identity in seen:
            raise ValueError("Duplicate receipt in handoff.")
        seen.add(identity)
        receipts.append(row["record"])
        quantity = cells["qty"]["value"]
        received += quantity
        if cells["usable"]["state"] == "blank":
            unknown += quantity
        elif cutoff is None or cells["usable"]["value"] <= cutoff:
            cleared += quantity
    if (received, cleared) != (result["values"]["received"], result["values"]["cleared"]):
        raise ValueError("The referenced receipts disagree with the reported totals.")
    return {
        "received": received,
        "documented_cleared": cleared,
        "clearance_unknown": unknown,
        "receipt_records": receipts,
        "promise_records": promises,
    }


def mismatch_locations(data, part="0007", lot="L1"):
    """Project the first divergence and the independent closing discrepancies for one lot."""
    index = EvidenceIndex(data)
    if data["workflow"] != "reconciliation":
        raise ValueError("Expected reconciliation evidence.")
    first = data["summary"]["first_divergence"]
    journal, balances = [], {}
    for finding in data["issues"]:
        if (
            first is not None
            and finding["subject"] == first
            and finding["code"] in ("event_mismatch", "missing_target_event", "unexpected_target_event")
        ):
            for ref in finding["evidence"]:
                table, row = index.locate(ref)
                journal.append((table["file"], row["record"], row["cells"]["to"]["raw"]))
        if finding["code"] == "balance_mismatch":
            facts = finding["context"]
            if facts["part"] == part and facts["lot"] == lot:
                balances[facts["location"]] = (facts["expected"], facts["observed"])
    return {
        "coverage": data["summary"]["coverage"],
        "event": first,
        "journal": journal,
        "balances": balances,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--line", help="Read one purchase line. Omit for the fictional inventory lot.")
    args = parser.parse_args()
    data = load_review(args.bundle)
    output = physical_receipts(data, args.line) if args.line else mismatch_locations(data)
    print(json.dumps(output, indent=2))
