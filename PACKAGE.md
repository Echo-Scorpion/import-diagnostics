# Import Diagnostics

An offline Python library and command-line reviewer for local exports. Track the source of a decision through grouping and joins. Inspect original text, typed values and the exact cells or records that contributed. Keep source files unchanged.

## Run a fictional review

Use Python 3.13 or 3.14. From the directory containing a locally built wheel, install it in a fresh environment and generate two versions of a fictional transfer.

```text
python -m pip install --no-index ./import_diagnostics-0.1.0.dev0-py3-none-any.whl
import-diagnostics demo my-review
```

Open the first printed `review.html` path under `my-review`. Movement `0007` has five outgoing pieces and four incoming. A quoted label wraps over physical lines 2–3. The incoming entry is on line 4. The second report links back to the first and shows the corrected cell.

```text
import-diagnostics compact my-review/inputs/review
import-diagnostics transfers my-review/inputs/review --packet shift-a --out reports
import-diagnostics transfers my-review/inputs/corrected --packet shift-a --out reports --previous reports/BUNDLE_ID
import-diagnostics check-review reports/NEW_BUNDLE_ID
```

Replace the bundle IDs with the values returned by the review commands. Run `python -m import_diagnostics --help` for more commands. A completed review returns exit status 0 even when it contains findings. An incomplete rich review returns 2 with details. A failed compact read emits no successful JSON.

## Use the library

```python
from import_diagnostics import EvidenceIndex, inspect_transfers

data = inspect_transfers("my-review/inputs/review", packet="shift-a").to_dict()
evidence = EvidenceIndex(data)
for issue in data["issues"]:
    for ref in issue["evidence"]:
        source, row = evidence.locate(ref)
        print(issue["subject"], source["file"], row["record"], row["cells"]["qty"]["raw"])
```

For new consumers, read an explicitly mapped table with `read_csv`, `read_xlsx` or `read_dbf`. Construct a `Report` from all the scans. A row’s `ref(role, *fields)` identifies the contribution to an issue or result. Check coverage before making decisions. All business policies in the demonstration workflows are illustrative.

For a small consumer you can work directly with the reader’s records. A header map pairs canonical keys with source names. The example reads the demo packet generated above.

```python
from import_diagnostics import positive_count, read_csv

columns = {"id": "movement", "leg": "leg", "part": "part",
           "bin": "location", "qty": "qty", "label": "label"}
scan = read_csv("my-review/inputs/review/transfers.csv", "moves",
                columns, columns=columns, converters={"qty": positive_count})
if not scan.complete:
    raise ValueError(scan.problems)
for row in scan.rows:
    qty = row.cells["qty"]
    print(row.origin.export(), row.raw["id"], qty.raw, qty.value, qty.state)
```

The first output refers to record 2, lines 2–3. The optional `positive_count` converter accepts positive whole counts in ASCII digits and strips padding only for the numeric value. Leave identifiers as text. Handle blank and invalid cells before computing any totals. Your consumer decides which values are valid and which records belong together.

## Limits

- The core uses Python’s standard library. Use the `xlsx` extra for workbooks. Select worksheets explicitly. Formula evaluation is unavailable. The default policy rejects formula cells. Explicitly accepted caches may be stale.
- The DBF reader supports dBASE III character and whole numeric fields without memo files. Deleted records retain their physical positions.
- For large, unsorted transfer CSVs use `compact` or `transfers --movement ID`. These create temporary SQLite files. A full rich report materializes its rows and suits smaller packets.
- All CSV paths respect the current Python CSV field size limit. The interpreter also limits decimal digits in integer conversions.
- Each review contains original values. Keep the bundle and its history private to authorized reviewers. Hashes check internal consistency. They do not establish who created an export.
- This development build makes no inventory changes. Production adoption and time savings remain unverified.

See the [usage guide](https://github.com/Echo-Scorpion/import-diagnostics/blob/main/docs/usage.md) for troubleshooting and [the API guide](https://github.com/Echo-Scorpion/import-diagnostics/blob/main/docs/format.md) for the report contract.

Copyright 2026 Echo-Scorpion. Licensed under Apache-2.0. The distribution includes `LICENSE`, `NOTICE` and `THIRD_PARTY.md`.
