# Reviewing an import

Run these examples from a checkout with Python 3.13 or 3.14. Each input here is synthetic. Use `python -m import_diagnostics --help` to list the commands. After [installation](../README.md#install-from-source), `import-diagnostics` also works away from the checkout. The built-in `demo` travels with the package. The `examples`, `demo` and `prototype` directories are checkout resources.

## Trace the two legs

```sh
python -m import_diagnostics transfers examples/01-multiline-mismatch --packet "Bin check" --out work/reviews
```

Open the returned `review` path under `work/reviews` to reproduce the [README screenshot](transfer-review.png) at a 1280 × 800 viewport. The original [CSV](../examples/01-multiline-mismatch/transfers.csv) has a header and two records. Its quoted label makes three physical data lines. Expand **Other fields** to see the full label. The role, record number and line span identify exactly where each quantity came from. The screenshot was captured from this project's offline viewer. The built-in demo generates the same values with its own line endings, so its byte digest can differ.

Without `--out` a rich review prints the whole report as UTF-8 JSON. With `--out` it writes a directory containing `report.json`, `review.html`, `changes.json` and `manifest.json`. Keep all four together, outside the inputs. Reports and scratch storage can contain the original values.

| Outcome | What to do |
| --- | --- |
| `ok`, exit 0 | The selected checks passed on this export. Check the scope and any unresolved earlier findings. |
| `review`, exit 0 | The read completed. Check `issues` and follow all references. Other groups can still have results. |
| `incomplete`, exit 2 | Read `gaps` and source `problems`. Recover missing evidence before acting. Partial data cannot support final decisions. |
| Command error | Check stderr and exit status. Discard interrupted output. A failed `compact` read has no usable answer. |

## Check a correction

```sh
python -m import_diagnostics demo work/bin-review
```

The example creates two inputs and two sibling review directories. The fictional receiving slip confirms five. In the second review choose **Changes** and follow the link back to the first. A valid correction changes only the incoming count and clears one finding.

For your own revisions keep an unchanged original and use a new copy for corrections. Reuse the same nonblank `--packet`, mappings, policy, selection and output parent. Replace `OLD_ID` and `NEW_ID` below with the returned `bundle` values. These commands use the inputs created by the demo.

```sh
python -m import_diagnostics transfers work/bin-review/inputs/review --packet shift-17 --out work/history
python -m import_diagnostics transfers work/bin-review/inputs/corrected --packet shift-17 --out work/history --previous work/history/OLD_ID --note "Receiving slip checked"
python -m import_diagnostics check-review work/history/NEW_ID
```

Check `correction.unverified` and `missing_checks` even when the latest status is `ok`. Replacing a disputed transfer with a header-only file cannot clear it. Neither can adding `7` in place of `0007`. [History and recovery](format.md#recovery-and-history) explains how to keep the evidence chain intact.

## More worked examples

| Packet | Derive the expected decision |
| --- | --- |
| [Reversed legs](../examples/02-reversed-legs/transfers.csv) | Both counts are five. Record 3 is outgoing, so the accepted order is `[3, 2]`. |
| [Two-way stock](../examples/07-two-way-stock/transfers.csv) | Opposite transfers cancel in total but have distinct IDs. Accept both. |
| [Mixed results](../examples/08-mixed-results/transfers.csv) | The parts differ for `0007`. The matching pair for `0008` still passes. |
| [Purchasing](../demo/purchasing) | P1 ordered ten and received six plus five. Three promise rows must never multiply receipts. The blank clearance for X stays unknown. |
| [Reconciliation](../demo/reconciliation) | Both journals move six of 24 units in M2. One names B, the other C. Equal overall totals hide the bin error. |
| [Assembly slots](../prototype/examples/duplicate-slot/assemblies.csv) | Records 2 and 11 both occupy the same parent and slot. Two different slots may use the same rail. |

```sh
python -m import_diagnostics purchasing demo/purchasing --as-of 2027-01-14
python -m import_diagnostics reconcile demo/reconciliation --cutoff 2027-01-14T10:00:00Z --observed complete
python -m demo.slots prototype/examples/duplicate-slot
```

Choose `--observed partial` when missing closing rows are unknown. Declare `complete` only when the closing export covers all positions in scope.

## Add a CSV layout

From the checkout root, run the [example consumer](../demo/layouts.py) with the standard export.

```sh
python -m demo.layouts standard examples/01-multiline-mismatch
```

The JSON report shows `review` for movement `0007`. The `quantity_mismatch` finding cites records 2 and 3. The command exits with 0 for a completed review and 2 for an incomplete read.

For another export of the same fields, add a filename and reader options to `LAYOUTS`. The `dock` entry selects a semicolon delimiter and renames two headings. The `warehouse` entry also sets Windows-1252. Keep the required fields and count conversion in the shared call. Select the layout explicitly so an unexpected header stops the import. The [worked test](../tests/test_handoff.py) builds both variants with a wrapped label and reversed legs.

## Workbooks and legacy tables

Install the [workbook extra](../README.md#install-from-source) for XLSX. Use unused destinations. To try DBF alone without the extra, add `--format dbf` to the generator and skip the workbook and showcase commands.

```sh
python -m demo.exporters work/native
python -m import_diagnostics workbook work/native/original/stock.xlsx --sheet Dispatch --sheet Receipt --header-row 2
python -m import_diagnostics dbf work/native/original/stock.dbf
python -m demo.showcase work/walkthrough
```

[The generator](../demo/exporters.py) writes original and corrected versions. For `0007` the conflicting counts are `Dispatch!E3` and `Receipt!E4`, or physical records 1 and 4 in the DBF. Deleted record 2 still occupies space. The separate movement `7` passes in both versions. Open `work/walkthrough/index.html` to explore 16 linked reviews offline. Keep the adjacent `reports` folder with it.

## Troubleshooting

| Symptom | Next check |
| --- | --- |
| Module or CLI missing | Run from the repository root or install with the same Python interpreter. For XLSX, install `".[xlsx]"` in that environment. |
| Wrong headers, codec or column count | Inspect the first problem and confirm the delimiter and encoding with the exporter. Use `--columns` for a transfer or `--profiles` for related CSVs. See [native locations](format.md#native-locations-and-limits). |
| Workbook ID appears as `0007` but is untrusted | The stored value may be numeric `7`. Export text IDs. Select sheets explicitly and use `--positions` for merged headers. Formula caches can be stale. |
| DBF memo or unknown encoding | Request a supported dBASE III export. Specify `--encoding` only for a known codec. Memo content and decimal fields are unsupported. |
| Too much memory or disk use | For transfers try `compact DIRECTORY` or `transfers DIRECTORY --movement 0007`. Pass `--scratch DIRECTORY` for an existing local staging folder. A whole selected group must still fit in memory. |
| Previous review will not link | Check packet, policy and mappings, keep sibling directories together and run `check-review`. Preserve the originals. Start a new history when the scope changes. |

See the [reader and report API](format.md) for conversions, reference validation, resource limits and a complete custom consumer example.
