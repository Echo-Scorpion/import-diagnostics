"""A consistent digest alone cannot prove internal evidence or coverage."""

import unittest
from copy import deepcopy
from pathlib import Path

from import_diagnostics import inspect_transfers
from import_diagnostics.model import fingerprint

ROOT = Path(__file__).resolve().parents[1]


def reseal(report):
    report["revision"] = fingerprint({k: v for k, v in report.items() if k != "revision"})
    return report


class ConsumerContractTests(unittest.TestCase):
    def setUp(self):
        self.data = inspect_transfers(
            ROOT / "examples/01-multiline-mismatch", packet="Cycle 2"
        ).to_dict()

    def test_consumer_resolves_both_legs_and_exact_raw_counts(self):
        from import_diagnostics import EvidenceIndex

        index = EvidenceIndex(self.data)
        (finding,) = self.data["issues"]
        located = [index.locate(ref) for ref in finding["evidence"]]
        self.assertEqual(
            [
                (s["file"], row["record"], row["start"], row["end"], row["cells"]["qty"]["raw"])
                for s, row in located
            ],
            [("transfers.csv", 2, 2, 3, "5"), ("transfers.csv", 3, 4, 4, "4")],
        )

    def test_dangling_foreign_or_unusable_citations_fail_closed(self):
        from import_diagnostics import validate_report

        for change in (
            {"source": "missing"},
            {"record": 999},
            {"fields": []},
            {"fields": ["moved"]},
            {"role": ""},
            {"record": False},
        ):
            data = deepcopy(self.data)
            data["issues"][0]["evidence"][0].update(change)
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "evidence"):
                validate_report(reseal(data))

    def test_status_claim_must_agree_with_actual_source_state(self):
        from import_diagnostics import validate_report

        for change in ({"status": "ok"}, {"complete": False}, {"gaps": ["missing expected table"]}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate_report(reseal({**self.data, **change}))
        for change in ({"state": "missing"}, {"sha256": None}, {"file": "../unrelated.csv"}):
            data = deepcopy(self.data)
            data["sources"]["transfers"].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate_report(reseal(data))

    def test_bad_record_number_or_span_cannot_be_certified(self):
        from import_diagnostics import validate_report

        for change in ({"record": 3}, {"record": 0}, {"end": 1}, {"start": None}):
            data = deepcopy(self.data)
            data["sources"]["transfers"]["rows"][0].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate_report(reseal(data))

    def test_partial_may_not_claim_a_result(self):
        from import_diagnostics import validate_report

        data = inspect_transfers(ROOT / "examples/09-quoted-id").to_dict()
        data.update(complete=False, status="incomplete", gaps=["interrupted"])
        with self.assertRaises(ValueError):
            validate_report(reseal(data))

    def test_valid_digest_does_not_excuse_corrupt_native_evidence(self):
        from import_diagnostics import validate_report

        changes = [
            lambda rows: rows[1].update(start=3),
            lambda rows: rows[1].update(record=5),
            lambda rows: rows[1]["cells"].pop("label"),
            lambda rows: rows[1]["cells"]["qty"].update(value={"hidden": 4}),
            lambda rows: rows[1]["cells"]["qty"].update(value=None, state="blank"),
            lambda rows: rows[1]["cells"]["qty"].update(raw=None),
        ]
        for n, change in enumerate(changes):
            data = deepcopy(self.data)
            change(data["sources"]["transfers"]["rows"])
            with self.subTest(change=n), self.assertRaises(ValueError):
                validate_report(reseal(data))

    def test_selected_id_can_have_gaps_but_never_overlapping_lines(self):
        from import_diagnostics import inspect_movement, validate_report

        data = inspect_movement(ROOT / "examples/01-multiline-mismatch", "0007").to_dict()
        second = data["sources"]["transfers"]["rows"][1]
        second.update(record=7, start=10, end=10)
        data["issues"][0]["evidence"][1]["record"] = 7
        data["summary"]["records_scanned"] = 6
        data["sources"]["transfers"]["profile"]["records_read"] = 6
        validate_report(reseal(data))
        second.update(start=3)
        with self.assertRaises(ValueError):
            validate_report(reseal(data))

    def test_changed_in_report_citation_does_not_resolve_to_the_old_row(self):
        from import_diagnostics import EvidenceIndex

        index = EvidenceIndex(self.data)
        ref = self.data["issues"][0]["evidence"][0]
        ref["record"] = 3
        with self.assertRaises(ValueError):
            index.locate(ref)

    def test_a_complete_read_cannot_drop_the_last_observation(self):
        from import_diagnostics import validate_report

        data = deepcopy(self.data)
        data["sources"]["transfers"]["rows"].pop()
        data["issues"][0]["evidence"].pop()
        with self.assertRaises(ValueError):
            validate_report(reseal(data))
