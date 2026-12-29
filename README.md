# Import Diagnostics

[![Verify imports](https://github.com/Echo-Scorpion/import-diagnostics/actions/workflows/verify.yml/badge.svg?branch=main)](https://github.com/Echo-Scorpion/import-diagnostics/actions/workflows/verify.yml)

**Five hinges left bin A. Four reached bin B. Which records should you check?**

Import Diagnostics is an offline Python library and CLI for developers building importers and reviewers investigating discrepancies. It keeps the original values and source locations behind a decision, even across groups, joins and corrected exports. It reads CSV, selected XLSX sheets and a subset of dBASE III. It leaves the inputs untouched.

## Try one transfer

From the repository root, use Python 3.13 or 3.14. The CSV and DBF paths need only the standard library. On Windows, `py -3.13` or `py -3.14` can replace `python`.

```sh
python -m import_diagnostics compact examples/01-multiline-mismatch
```

The command exits with code 0 and writes this single line to stdout.

```json
{"status":"review","accepted":[],"issues":[{"movement":"0007","code":"quantity_mismatch","rows":[{"record":2,"start":2,"end":3},{"record":3,"start":4,"end":4}]}]}
```

In the [fictional CSV](examples/01-multiline-mismatch/transfers.csv), `0007` occurs twice by design. A quoted label wraps, so outgoing record 2 spans lines 2–3. Incoming record 3 starts on line 4. The quantities disagree, so the [answer](expected/01-multiline-mismatch.json) cites both records. The file alone cannot tell you which count to correct.

## See the evidence

```sh
python -m import_diagnostics demo work/bin-review
```

Open the printed `review` path relative to `work/bin-review`. Expand **Other fields** or search for `zinc`. In `corrected`, choose **Changes** to see the receiving count change from 4 to 5 in a copy. A linked review can still have unverified findings when rows disappear.

![Offline review of movement 0007 comparing five units from A on lines 2–3 with four received in B on line 4](docs/transfer-review.png)

[Reproduce the screenshot and try the other examples](docs/usage.md). Keep reports as private as the original exports. They contain source values.

## Install from source

In a fresh virtual environment at the checkout root, install the CLI and library. The build fetches build tools. For Excel support use `python -m pip install ".[xlsx]"` in place of the first line.

```sh
python -m pip install .
import-diagnostics --help
```

## Follow a finding in Python

```python
from import_diagnostics import EvidenceIndex, inspect_transfers

data = inspect_transfers("examples/01-multiline-mismatch", packet="shift-17").to_dict()
index = EvidenceIndex(data)
for issue in data["issues"]:
    for ref in issue["evidence"]:
        source, row = index.locate(ref)
        print(ref["role"], source["file"], row["record"], row["start"], row["end"],
              row["cells"]["qty"]["raw"])
```

```text
out transfers.csv 2 2 3 5
in transfers.csv 3 4 4 4
```

For different business rules, [read rows directly](docs/format.md#read-rows-without-building-a-report) or [build a consumer](docs/format.md#add-a-consumer). Keep identifiers as text. `0007` and `7` are different movements.

## Scope and maturity

This is a development snapshot (`0.1.0.dev0`). The examples illustrate policies, including purchasing and inventory reconciliation. The project has no live ERP integration and posts no transactions. Production adoption, human correction time and engineering savings are unverified.

- A complete review can contain findings. Inspect `status`, `issues` and any `correction.unverified` count. An incomplete review withholds final results.
- Use trusted inputs. XLSX handling is for small selected sheets and never recalculates formulas. DBF support covers dBASE III character and whole numeric fields without memos.
- Full reports and individual groups must fit in memory. For large transfer CSVs use `compact` or `transfers --movement ID` with local SQLite scratch space. Checksums cannot authenticate an exporter.

[Usage and troubleshooting](docs/usage.md) · [API and report format](docs/format.md) · [Transfer rules](SPEC.md) · [Build and test](docs/development.md) · [Original CSV examples](prototype/README.md)

[Contributing](CONTRIBUTING.md) · [Community expectations](CODE_OF_CONDUCT.md) · [Security](SECURITY.md) · [Apache-2.0](LICENSE) · [Notice](NOTICE) · [Third-party provenance](THIRD_PARTY.md)
