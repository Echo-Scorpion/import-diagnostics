"""Local, immutable review bundles and conservative position-by-position comparisons."""

import json
import re
from collections import Counter
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from .contract import validate_report
from .model import Report, fingerprint
from .render import render_review

FORMAT = "import-review/v1"
FILES = {"report.json", "changes.json", "review.html"}


def _source(source):
    return {k: source.get(k) for k in ("state", "file", "kind", "sha256")}


def _scope(data):
    # Exclude observations such as deleted records, layout sizes and the number
    # of merged ranges. A change of scope can never prove a correction.
    fields = (
        "columns",
        "positions",
        "sheet",
        "header_row",
        "formula",
        "text_fields",
        "delimiter",
        "encoding",
        "selection",
    )
    roles = {}
    for key, source in data["sources"].items():
        profile = source["profile"]
        options = {k: profile.get(k) for k in fields}
        if source["kind"] == "dbf":
            # Driver metadata is an observation. A missing DBF has no driver,
            # while the caller's explicit code page selection is still known.
            options["encoding"] = profile.get("requested_encoding", options["encoding"])
        roles[key] = (source["file"], source["kind"], options)
    # Python considers True == 1. A boolean option and a numeric filter are
    # different JSON settings and must not share a correction history.
    return fingerprint((data["workflow"], data["policy"], data["settings"], roles))


def _diff_cells(key, old, new):
    # Coordinates describe *where* a difference was observed. Two rows at the
    # same address may represent different entities after a sort or insertion.
    if old["state"] != "complete" or new["state"] != "complete":
        return
    left, right = ({r["record"]: r["cells"] for r in table["rows"]} for table in (old, new))
    for n in sorted(left.keys() | right.keys()):
        a, b = left.get(n, {}), right.get(n, {})
        for field in sorted(a.keys() | b.keys()):
            if fingerprint(a.get(field)) != fingerprint(b.get(field)):
                yield {
                    "source": key,
                    "record": n,
                    "field": field,
                    "before": a.get(field),
                    "after": b.get(field),
                }


def compare(previous: dict, current: dict) -> dict:
    """Compare validated revisions of the same explicitly identified packet."""
    return _compare(previous, current, [])


def _compare(previous, current, pending):
    validate_report(previous)
    validate_report(current)
    if not current["packet"].strip() or current["packet"] != previous["packet"]:
        raise ValueError("Select the same explicit packet ID for both reviews.")
    if _scope(previous) != _scope(current):
        raise ValueError("Review scope changed. Start a separate history for this policy or selection.")
    changes = {
        "comparison": 2,
        "from_revision": previous["revision"],
        "to_revision": current["revision"],
        "sources": [],
        "cells": [],
        "cleared": [],
        "unverified": [],
        "new": [],
        "unchanged": [],
    }
    for key, old in previous["sources"].items():
        new = current["sources"][key]
        if (
            old["kind"] == "dbf"
            and old["state"] == new["state"] == "complete"
            and (old["profile"]["encoding"] != new["profile"]["encoding"])
        ):
            raise ValueError("Review scope changed. Check the DBF code page.")
        if _source(old) != _source(new):
            changes["sources"].append({"source": key, "before": _source(old), "after": _source(new)})
        changes["cells"].extend(_diff_cells(key, old, new))

    def entity(item):
        if "identity" in item:
            return ("identity", *item["identity"])
        if "location" in item:
            loc = item["location"]
            return (
                "input",
                tuple(
                    (k, loc[k])
                    for k in ("source", "record", "field", "address", "offset", "start", "end")
                    if k in loc
                ),
            )
        return ("subject", item["subject"])

    def describe(key, subject, code):
        description = {"subject": subject, "code": code}
        if key[0] == "input":
            description["location"] = dict(key[1])
        return description

    old_counts, new_counts = (
        Counter((entity(i), i["subject"], i["code"]) for i in d["issues"]) for d in (previous, current)
    )
    accepted = {entity(r) for r in current["results"] + current.get("checks", [])}
    still_open = {entity(i) for i in current["issues"]}
    verified = accepted - still_open
    requirements = {}
    for issue in [*previous["issues"], *pending]:
        finding = entity(issue), issue["subject"], issue["code"]
        # Keep the same obligations even when the preceding revision no
        # longer contained the row which originally raised the discrepancy.
        # The preceding report and its open history can describe the same
        # occurrences. Preserve the larger count without adding them twice.
        old_counts[finding] = max(old_counts[finding], issue.get("occurrences", 1))
        required = requirements.setdefault(finding, set())
        required.update(("identity", *check) for check in issue.get("required_checks", []))
    for (key, subject, code), required in requirements.items():
        finding = key, subject, code
        if current["complete"] and key in verified and required <= verified:
            continue
        if not required and new_counts[finding] >= old_counts[finding]:
            # All occurrences will still be in the next comparison's input.
            continue
        outstanding = describe(key, subject, code)
        if old_counts[finding] > 1:
            outstanding["occurrences"] = old_counts[finding]
        if key[0] == "identity":
            outstanding["identity"] = list(key[1:])
        outstanding["required_checks"] = [list(x[1:]) for x in sorted(required)]
        outstanding["missing_checks"] = [list(x[1:]) for x in sorted(required - verified)]
        changes.setdefault("pending_checks", []).append(outstanding)
    for key, subject, code in (old_counts - new_counts).elements():
        cleared = (
            current["complete"] and key in verified and requirements[key, subject, code] <= verified
        )
        changes["cleared" if cleared else "unverified"].append(describe(key, subject, code))
    for key, subject, code in (new_counts - old_counts).elements():
        changes["new"].append(describe(key, subject, code))
    for key, subject, code in (old_counts & new_counts).elements():
        changes["unchanged"].append(describe(key, subject, code))
    return changes


def _json_bytes(data):
    return (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()


def _read(folder: Path):
    if folder.is_symlink() or not re.fullmatch("[0-9a-f]{64}", folder.name):
        raise ValueError("Select an unmodified review directory.")
    try:
        manifest = json.loads((folder / "manifest.json").read_bytes())
        if (
            not isinstance(manifest, dict)
            or manifest.get("format") != FORMAT
            or not isinstance(manifest.get("files"), dict)
            or set(manifest["files"]) != FILES
            or fingerprint(manifest) != folder.name
        ):
            raise ValueError("Review manifest does not match its directory.")
        contents = {}
        for name in FILES:
            file = folder / name
            if file.is_symlink():
                raise ValueError("Review files must be regular files.")
            raw = file.read_bytes()
            if sha256(raw).hexdigest() != manifest["files"][name]:
                raise ValueError(f"Review file {name} has changed.")
            if name.endswith(".json"):
                contents[name] = json.loads(raw)
        data = contents["report.json"]
        validate_report(data)
        changes = contents["changes.json"]
        if not isinstance(changes, dict) or changes.get("to_revision") != data["revision"]:
            raise ValueError("History does not match this revision.")
        parent = changes.get("previous")
        if "previous" not in changes or (
            parent is None and set(changes) != {"previous", "note", "to_revision"}
        ):
            raise ValueError("Malformed initial review.")
        if parent is not None and (
            not isinstance(parent, str) or not re.fullmatch("[0-9a-f]{64}", parent)
        ):
            raise ValueError("Invalid prior review reference.")
        return data, changes
    except OSError as error:
        raise ValueError("Review is missing or incomplete.") from error


def load_review(folder) -> dict:
    """Verify this bundle before returning a detached JSON-compatible report."""
    return _read(Path(folder))[0]


def verify_history(folder) -> list[str]:
    """Walk the local links, newest first. These are consistency checks, not signatures."""
    chain, _, _ = _history(Path(folder))
    return chain


def _history(folder):
    # Check the digest of each link first, then replay from the
    # oldest report. Keep paths instead of an entire chain of rich reports
    # in memory. A stored list of pending checks never grants clearance.
    chain = []
    seen = set()
    while True:
        if folder.name in seen:
            raise ValueError("Repeated review in history.")
        seen.add(folder.name)
        chain.append(folder.name)
        data, changes = _read(folder)
        if changes["previous"] is None:
            break
        folder = folder.parent / changes["previous"]
    pending = []
    for name in reversed(chain[:-1]):
        later, changes = _read(folder.parent / name)
        expected = _compare(data, later, pending)
        pending = expected.get("pending_checks", [])
        observed = {k: v for k, v in changes.items() if k not in ("previous", "note")}
        if "comparison" not in observed:
            # Earlier development bundles only stored pending sub-checks.
            # Reconstruct other obligations, but still reject any link that
            # lost an actual finding or claimed an unsupported clearance.
            expected.pop("comparison", None)
            subchecks = [item for item in pending if item["required_checks"]]
            if subchecks:
                expected["pending_checks"] = subchecks
            else:
                expected.pop("pending_checks", None)
        if fingerprint(observed) != fingerprint(expected):
            raise ValueError("Correction history is inconsistent with the stored evidence.")
        data = later
    return chain, data, pending


def save_review(report: Report, output, *, previous=None, note="") -> Path:
    """Write a new content-addressed directory. Never edit an existing bundle."""
    root = Path(output)
    data = report.to_dict()
    validate_report(data)
    if previous is not None:
        earlier = Path(previous)
        if earlier.parent.resolve() != root.resolve():
            raise ValueError("Keep the entire correction history in one output directory.")
        _, prior_data, pending = _history(earlier)
        changes = _compare(prior_data, data, pending)
        changes["previous"] = earlier.name
    else:
        changes = {"previous": None, "to_revision": data["revision"]}
    changes["note"] = note
    contents = {
        "report.json": _json_bytes(data),
        "changes.json": _json_bytes(changes),
        "review.html": render_review(data, changes).encode(),
    }
    manifest = {"format": FORMAT, "files": {k: sha256(v).hexdigest() for k, v in contents.items()}}
    destination = root / fingerprint(manifest)
    root.mkdir(parents=True, exist_ok=True)
    if not destination.exists():
        with TemporaryDirectory(prefix=".writing-", dir=root) as temp:
            staging = Path(temp) / destination.name
            staging.mkdir()
            for name, raw in contents.items():
                (staging / name).write_bytes(raw)
            (staging / "manifest.json").write_bytes(_json_bytes(manifest))
            _read(staging)
            try:
                staging.rename(destination)
            except OSError:
                if not destination.exists():
                    raise
    _read(destination)
    return destination
