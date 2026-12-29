"""Generate unsorted cases from known answers, without a production parser or classifier."""

import json
import unittest
from io import BytesIO
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory

from import_diagnostics import EvidenceIndex, inspect_transfers, review_transfers, stage_transfers

COLUMNS = ("movement", "leg", "part", "location", "qty", "label")
# Quantities, part and location conflict together to exercise rule order.
SCENARIOS = [
    (None, None, [("out", "0007,XL", "A", "005"), ("in", "0007,XL", "B", "5")]),
    ("invalid_quantity", "qty", [("out", "P", "A", "5"), ("in", "P", "B", "")]),
    ("leg_count", "leg", [("in", "P", "A", "7")]),
    ("part_mismatch", "part", [("out", "X", "A", "3"), ("in", "x", "A", "5")]),
    ("same_location", "location", [("out", "X", "A", "3"), ("in", "X", "A", "5")]),
    ("quantity_mismatch", "qty", [("out", "X", "A", "3"), ("in", "X", "B", "5")]),
    ("leg_count", "leg", [("out", "X", "A", "3"), ("in", "X", "B", "3"), ("in", "X", "B", "3")]),
    ("invalid_quantity", "qty", [("out", "X", "A", "0"), ("in", "X", "B", "5"), ("in", "X", "C", "5")]),
]


def quoted(value):
    return '"' + value.replace('"', '""') + '"'


def packet(seed):
    # All fields are quoted. Newlines in the known values directly determine physical spans.
    pending = []
    answers = {}
    for n in range(200):
        key = ["0007", "7"][n] if n < 2 else f"Q,{n:04}"
        code, column, legs = SCENARIOS[n % len(SCENARIOS)]
        answers[key] = (code, column)
        for i, leg in enumerate(legs):
            caption = 'Crème, "hinge"' + "\r\nboxed" * ((n + i) % 3) if n % 5 else ""
            pending.append((key, *leg, caption))
    Random(seed).shuffle(pending)
    physical = 2
    expected_rows, groups, pieces = {}, {}, ["\ufeff" + ",".join(COLUMNS) + "\r\n"]
    for number, fields in enumerate(pending, start=2):
        pieces.append(",".join(map(quoted, fields)) + "\r\n")
        end = physical + fields[-1].count("\n")
        pos = {"record": number, "start": physical, "end": end}
        expected_rows[number] = (pos, dict(zip(COLUMNS, fields)))
        groups.setdefault(fields[0], []).append(pos)
        physical = end + 1
    compact = {"status": "review", "accepted": [], "issues": []}
    for key, positions in groups.items():
        code, _ = answers[key]
        if code:
            compact["issues"].append({"movement": key, "code": code, "rows": positions})
        else:
            by_role = {expected_rows[p["record"]][1]["leg"]: p["record"] for p in positions}
            compact["accepted"].append(
                {
                    "movement": key,
                    "part": "0007,XL",
                    "source": "A",
                    "destination": "B",
                    "qty": 5,
                    "records": [by_role["out"], by_role["in"]],
                }
            )
    return "".join(pieces).encode(), expected_rows, groups, answers, compact


class ParityTests(unittest.TestCase):
    def test_each_citation_survives_permutation_and_both_paths(self):
        for seed in (13, 97, 2107):
            with self.subTest(seed=seed), TemporaryDirectory() as folder:
                raw, oracle, groups, answers, expected = packet(seed)
                path = Path(folder) / "transfers.csv"
                path.write_bytes(raw)
                report = inspect_transfers(folder)
                self.assertEqual(review_transfers(report.sources["transfers"].rows), expected)
                data = report.to_dict()
                index = EvidenceIndex(data)
                self.assertEqual([r["values"] for r in data["results"]], expected["accepted"])
                self.assertEqual(
                    [(r["subject"], r["code"]) for r in data["issues"]],
                    [(r["movement"], r["code"]) for r in expected["issues"]],
                )
                covered = []
                for item in data["issues"] + data["results"]:
                    key = item["subject"]
                    column = answers[key][1]
                    actual = []
                    for ref in item["evidence"]:
                        src, row = index.locate(ref)
                        number = row["record"]
                        covered.append(number)
                        actual.append({k: row[k] for k in ("record", "start", "end")})
                        self.assertEqual(src["file"], "transfers.csv")
                        self.assertEqual(ref["fields"], [column] if column else list(COLUMNS))
                        self.assertEqual(ref["role"], oracle[number][1]["leg"])
                        self.assertEqual(
                            {k: v["raw"] for k, v in row["cells"].items()}, oracle[number][1]
                        )
                        for name in ("qty", "label"):
                            self.assertEqual(
                                row["cells"][name]["state"] == "blank", oracle[number][1][name] == ""
                            )
                    self.assertEqual(actual, groups[key])
                self.assertEqual(sorted(covered), sorted(oracle))
                with stage_transfers(folder) as store:
                    stream = BytesIO()
                    store.write_compact(stream)
                    self.assertEqual(json.loads(stream.getvalue()), expected)
                    self.assertEqual(store.digest, data["sources"]["transfers"]["sha256"])
                    for key in ("0007", "7", "Q,0006"):
                        view = store.explain(key).to_dict()
                        self.assertEqual(
                            view["sources"]["transfers"]["rows"],
                            [data["sources"]["transfers"]["rows"][r["record"] - 2] for r in groups[key]],
                        )
                self.assertEqual(path.read_bytes(), raw)
