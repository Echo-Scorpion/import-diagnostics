# Reading and writing an evidence report

A missing file, a blank quantity, and a verified zero call for different actions. Start with the reading profile and the declared inputs. A reviewer should be able to find the original text before deciding which value to change.

## From the first CSV to a finding

```python
from import_diagnostics import EvidenceIndex, inspect_transfers

data = inspect_transfers("examples/01-multiline-mismatch", packet="shift-17").to_dict()
index = EvidenceIndex(data)
issue, = data["issues"]
assert issue["code"] == "quantity_mismatch"
details = []
for ref in issue["evidence"]:
    source, row = index.locate(ref)
    cell = row["cells"]["qty"]
    details.append((ref["role"], row["record"], row["start"], row["end"], cell["raw"], cell["value"]))
assert details == [("out", 2, 2, 3, "5", 5), ("in", 3, 4, 4, "4", 4)]
```

The incoming reference in this report is `{"source":"transfers","record":3,"role":"in","fields":["qty"]}`. Its row includes the other fields too. The source holds the file name, profile and SHA-256 of the input bytes. In the [quoted example](../examples/09-quoted-id/transfers.csv) the comma is part of one ID and `005` and `5` compare equal as quantities. The raw text remains available in each cell.

## Read rows without building a report

If the caller already owns its output format, a `Scan` gives you the original fields, converted values and native locations directly. The mapping goes from your field names to the source headers. The same keys work with another delimiter or encoding.

```python
from import_diagnostics import positive_count, read_csv

required = ("transfer", "direction", "item", "bin", "count", "description")
profile = {
    "encoding": "utf-8-sig",
    "delimiter": ",",
    "columns": {"transfer": "movement", "direction": "leg", "item": "part",
                "bin": "location", "count": "qty", "description": "label"},
}
scan = read_csv("examples/09-quoted-id/transfers.csv", "dispatch", required,
                converters={"count": positive_count}, **profile)
if not scan.complete:
    raise ValueError(scan.problems)
first = scan.rows[0]
place = first.origin
count = first.cells["count"]
assert (place.record, place.start, place.end) == (2, 2, 2)
assert first.raw["item"] == "0007,XL"
assert (count.raw, count.value, count.state) == ("005", 5, "value")
```

`first.raw` returns a text dictionary and `first.origin.export()` returns a dictionary with the native position. For a workbook use the cell's `address` and the sheet in `scan.profile`. A complete read can still have blanks or invalid fields. Branch on the cell state before computing any totals.

When several exports feed one consumer, choose a `profile` for each layout and reuse the same call. Keep `required` separate so a missing map entry cannot silently remove a required field. An unmapped field must appear under its own name.

### Check a rejected header

If a CSV header fails, check the `header` problem in `scan.problems`. For example, a semicolon export with `Note;Amount;Amount` where the third heading should be `Item No` gives `Missing 'Item No'. Repeated 'Amount' in columns 2, 3.` Verify both columns against the export specification and request a corrected file. The reader accepts reordered headings and never chooses between duplicates.

Header positions count CSV fields from one, even when a quoted heading wraps onto another line. Messages name only configured headings. They show unexpected fields by position because the first record could contain data. Each list shows up to eight positions and flags any further ones. Use the problem code and record span for automation.

If a replacement still has a header error in the same place, the history can mark the finding `unchanged`. Read the latest message to see which headings still need attention.

### Convert counts explicitly

Use `positive_count` only for columns requiring positive ASCII whole counts. It rejects zero, signs, spaces, separators and non-ASCII digits. The reader retains the original text and converts only the significant digits. Even 4,300 leading zeros followed by a 1 yield the integer 1. An empty field bypasses conversion and stays blank. Leave converters out for text IDs, including numeric-looking keys. A consumer with other rules can supply its own conversion functions.

## Add a consumer

This example defines an engineering check outside the library. The two occurrences of the same assembly slot are evidence of a collision. Repeated movement IDs in a transfer are legitimate.

```python
from collections import defaultdict
from import_diagnostics import Report, read_csv, validate_report

scan = read_csv("prototype/examples/duplicate-slot/assemblies.csv", "positions",
                ("parent", "slot", "child", "qty"), converters={"qty": int})
review = Report("slot-check", [scan], policy="1", packet="assembly-17")
groups = defaultdict(list)
if review.complete:
    for row in scan.rows:
        groups[row.raw["parent"], row.raw["slot"]].append(row)
    for (parent, slot), rows in groups.items():
        if len(rows) > 1:
            review.issue("duplicate_slot", f"{parent} / {slot}", "Compare all occurrences.",
                         *(r.ref("position", "parent", "slot", "child") for r in rows),
                         identity=("slot", parent, slot))
data = review.to_dict()
validate_report(data)
assert [r["record"] for r in data["issues"][0]["evidence"]] == [2, 11]
```

See [the complete slot consumer](../demo/slots.py) for the stock join and checks on missing definitions. [The handoff example](../demo/handoff.py) reads a saved report and recalculates receipt counts and movement locations independently. Neither requires application code or a live service.

1. Give each input a distinct role. Include missing or broken inputs when constructing `Report`. Omitting the scan hides the gap. A `Scan` stores rows, profile, digest, state and any problems. It exposes `complete` even when individual fields need review.
2. Read IDs as text. Map canonical field names to literal column names with `columns`. A converter takes nonblank text and returns a finite JSON scalar or raises `ValueError`. Blank input bypasses conversion. Rejecting one field preserves the record and marks the cell `invalid`. Decide which groups the bad value affects before computing totals. The slot example above checks only identity.
3. Check `review.complete`. Use `review.withhold(reason)` before recording any positive decision if application coverage is inadequate. Report supported discrepancies even when no overall verdict is possible. Consult `review.gaps` and each source's `problems`. Never use a source's complete flag as an inventory authorization.
4. Retain row objects when indexing or joining. Cite `row.ref(role, *fields)` for every contributor in source order. Omitting field names cites the entire row. Use `review.issue(code, subject, message, *refs, context=..., identity=...)` for a discrepancy and `review.result(subject, values, *refs, identity=...)` for a supported result. Keep `values`, settings and context JSON-compatible. Supply a stable tuple of strings for each independent entity, such as `("line", "X")` and `("receipt", "X")`.
5. Use `review.exclude(reason, *refs)` for rows deliberately left out of a calculation. Use `review.confirm(identity, *refs)` for a passing sub-check, such as a matched journal entry while the closing count is still wrong. If resolution requires several such checks, include their tuple keys in `required_checks=` on the original issue. Positive claims require complete coverage. A structurally complete review can contain both findings and unrelated valid results.
6. For a new format, populate `Cell`, `Origin`, `Record` and a named `Scan` from one exact version. Use `scan.load(path)` for a small file or calculate the digest over the bytes actually read. Use `scan.fail(code, message, ...)` for structural errors and `scan.finish()` only at a reliable end. Keep reader options in the profile. Include decisions that affect interpretation in `policy` or `settings`. Advance the policy version when business rules or conversions change.

## What travels with a decision

`report.json` is a UTF-8 JSON object. Use `load_review(folder)` for a bundle, or `validate_report(data)` for a decoded report. `EvidenceIndex(data)` validates and indexes once. Treat the decoded object as read-only. Pass a reference from that same object to `locate`. Reload and revalidate after a change.

| Field | Meaning |
| --- | --- |
| `format`, `revision` | `import-diagnostics/v1` and the SHA-256 of the remaining JSON object serialized with sorted keys, UTF-8, compact separators and literal Unicode. A bundle's directory ID covers additional files. |
| `workflow`, `policy`, `settings`, `packet` | Application scope, including the cutoff or selected movement. A nonblank packet ID is required for comparison. |
| `status`, `complete`, `gaps` | `ok`, `review` or `incomplete`. A full read can have findings. An incomplete review cannot certify results or sub-checks. |
| `sources` | Map of role to relative file name, kind, byte digest, profile, state, problems and rows. A missing file has no byte digest. A header-only export is a complete observation of no rows. |
| `rows[].cells` | Map from canonical field to `raw`, `value`, `state` and optional native address or details. States are `value`, `blank`, `invalid`, `untrusted` and `error`. Only `value` has a non-null typed result. |
| `issues`, `results` | Findings with code, message and optional context, or decisions with values. Both carry citations. An absent input can only have a source-level location. Never invent coordinates for a missing row. |
| `checks`, `excluded`, `summary` | Independent passing checks, rows omitted from arithmetic with reasons, and application-specific facts such as coverage and totals. |

Validation checks internal consistency, including mapped columns, line spans, reader counts, selected rows, DBF record positions and references. It cannot establish which source is authoritative, prove that an exporter supplied every real event, authenticate the author or infer whether an application cited all of its business evidence. Retain the original files and compare their digests if provenance is in doubt.

## Native locations and limits

**CSV** uses logical record 1 for the header and inclusive one-based physical lines. A field's `raw` value is decoded text after CSV quoting, including embedded newlines. CSV quotation marks and separator bytes remain in the original export. Headers must match the declared set exactly once. The default codec is UTF-8 with an optional BOM. Supply a declared encoding and delimiter when necessary. One table can use a different profile from another. For example, a `--profiles` file for purchasing can contain the following mapping.

```json
{"receipts":{"encoding":"cp1252","delimiter":";","columns":{"usable":"Cleared on"}}}
```

A transfer `--columns` file contains just the field map. Use `--delimiter` and `--encoding` alongside it. A failed decode stops the read. A UTF-8 mark mid-file or a plausible UTF-8 sequence under Windows-1252 or Latin-1 can be ambiguous. The reader fails closed on those patterns, including possible false positives. Many mixed encodings are inherently indistinguishable. Confirm the original encoding and obtain a consistent export. No automatic repair is attempted.

For example, the Windows-1252 label `Pin Ø½` contains adjacent bytes `D8 BD` that also form a valid UTF-8 sequence. Even a correctly declared Windows-1252 file can therefore produce `ambiguous_encoding`. Check the original text with the producer and request a fresh UTF-8 export. Read that replacement as UTF-8 and verify the label. Simply changing the decoder on the original bytes can change the text.

The CSV reader respects Python's active `csv.field_size_limit()`. In the tested environments the limit was 131,072 characters per field. Exceeding it stops the read at the affected record. The spooled path has the same limit. Significant decimal digits are also subject to the interpreter's integer conversion limit. The library leaves both process settings unchanged.

### Counts at the limits of the host

In the tested environments an integer with up to 4,300 significant digits could be written to JSON. The limit concerns the converted number. The original text stays available. A consumer using `positive_count` receives an invalid cell if the value cannot be represented.

The transfer reviewer can still compare the raw digits exactly. It follows the usual rule order through `quantity_mismatch`. If an otherwise valid pair agrees but its count cannot be exported as an integer, `quantity_limit` cites both legs. Unaffected movements keep their own decisions. Correct any bad quantities or units in an authoritative copy and re-run. Never truncate an ID or a count to fit.

An exact receipt total can exceed the limit even if every row fits. If the order is already known to be exceeded, `over_receipt` retains all the witnesses and explains why `context.received` is null. In reconciliation, an unrepresentable balance or sum makes the review incomplete. The affected total is unavailable and `quantity_limit` identifies the inputs. A complete replacement must also account for the original balance or event keys before it can confirm the total.

**XLSX** uses `read_xlsx(path, name, fields, sheet=..., header_row=...)` or `inspect_workbook(path, sheets=[...])`. Only the selected sheets contribute. Row numbers and A1 addresses are native to the named sheet. `raw` is the stored value as exposed by the workbook reader, or the formula text. Details preserve the cell type and number format. Excel display formatting is not an identifier. Supply actual text IDs. A numeric 7 displayed as 0007 stays untrusted.

Named headers must be unambiguous. A populated column with no header needs an explicit projection. For a merged header, specify every column by letter in `--positions` or `positions=`, for example `{"movement":"A","leg":"B","part":"C","location":"D","qty":"E","label":"F"}`. Only these mapped columns participate. The merged anchor is recorded. Merged data cells and error values require review. An empty cell retains its address.

The workbook opens twice from identical bytes. The default `formula="reject"` records formulas but never authorizes them. The opt-in `"cached"` policy allows a usable stored result for a non-ID field and labels its freshness unknown. It never recalculates, runs macros, follows workbook links or reconstructs IDs from a formula. A cached value can be stale. Re-export verified values if that affects a decision.

The workbook reader is for small trusted packets. It refuses archives above 32 MiB of declared decompressed data and selections above 250,000 cells per worksheet, including the header and rectangular blank space. With explicit positions, the width is the mapped column count. This bounds the review grid, not the parser's total memory. Use a smaller export if spreadsheet formatting expands the used range.

**DBF** uses `read_dbf(path, name, fields, ...)` or `inspect_dbf(path)` for dBASE III version 03. Only character and zero-decimal numeric fields are supported. The mapper defaults to uppercase source names. Matching is exact. Physical record numbers start at 1. Byte offsets are zero-based. Deleted records retain their physical record number and offset in `profile.deleted` and never enter totals. `details.stored` retains field padding. Character values lose only right padding and numeric fields lose surrounding ASCII spaces. Text identifiers cannot be recovered from numeric formatting. A declared code page can be supplied explicitly. Recognized language drivers 01, 02 and 03 select CP437, CP850 and Windows-1252. Ambiguous Western encodings are flagged as with CSV. A version 83 memo export reports whether a DBT sidecar was found. It never reads the memo payload. Unknown drivers without an override, mismatched layouts and truncated records stop the review.

## Example policy boundaries

| Caller | Input and decision |
| --- | --- |
| Transfers | `transfers.csv` or an equivalent native table. [SPEC.md](../SPEC.md) defines rule order and outgoing-first accepted records. Blank movement, part or location IDs outside the supplied profile require review. An untrusted workbook or DBF cell blocks the group. |
| Purchasing | `lines.csv`, `receipts.csv` and `promises.csv`. Count unique arrivals once per line. Keep each confirmation occurrence. Check receipt identity before arithmetic. A blank clearance date means unknown. A later clearance date is pending at the cutoff. `--as-of` is inclusive. |
| Reconciliation | `opening.csv`, `source.csv`, `target.csv` and `observed.csv`. Compare exact event IDs in timestamp and ID order through an inclusive UTC cutoff. Replay whole EA movements per part, lot and location. Distinguish an explicit zero, a key absent from a declared complete closing export and an unknown in a partial export. Missing history cannot prove the first divergence. |
| Engineering | [An independent example](../demo/slots.py) keys positions by parent and slot and links each child to stock or an assembly definition. It performs no planning or material allocation. |

## Recovery and history

- For a malformed source, inspect the first structural problem. A retained prefix may still identify the last readable rows. It cannot justify a final decision. For a missing file or sheet, restore the named input. For repeated headings, request a corrected export. If unique headings have changed, verify the column mapping against the export specification. Changing the mapping starts a separate history. For missing clearance or unknown journal history, obtain the missing evidence.
- Change the export in a verified new copy. Keep the original bytes. Use `save_review(review, output, previous=folder, note="...")` to add a sibling bundle. The CLI accepts the equivalent `--out`, `--previous` and `--note` flags. The library caller chooses an output folder outside the packet.
- Each immutable directory contains `review.html`, `report.json`, `changes.json` and `manifest.json`. Writes use a staging directory and a final rename. Identical submissions reuse a verified bundle. Keep the sibling directories together. `verify_history(folder)` returns their IDs newest first and recomputes comparisons. The viewer is static and does not recheck files every time it opens.
- `compare(old, new)` checks matching packet, workflow, policy, settings, inputs, mappings and selections. A changed scope starts a separate history. A changed position identifies what was seen there, even if a sort or insertion changed the entity. No record identity is inferred from a shared coordinate.
- A finding is cleared only if a complete later revision positively verifies that entity and the checks it requires. New and unchanged findings are counted separately. A changed file digest alone cannot prove a correction. A change from a numeric to a Boolean cache value is a cell change even when the two compare equal in Python.
- `compare` checks the two reports provided. Linked reviews replay the entire chain. They retain outstanding subjects, identities, source locations and occurrence counts in `changes.json` as `pending_checks`. An unrelated later success cannot erase an earlier missing group. The current export can be `ok` while `correction.unverified` is positive. Source errors without a stable business identity can require manual review even after a valid replacement arrives. A new note alone cannot close a finding.
- The CLI also returns `missing_checks` when a required confirmation is outstanding. For example, `["assigned-receipt", "R3", "P1"]` calls for receipt R3 on the original line P1. This can occur even if the excess itself is still listed as unchanged. Printed reviews include the missing evidence alongside the current finding.
- Purchasing policy 2 requires every original contributing receipt on its original order line. Moving a receipt to another valid order can explain the new total but cannot establish a correction on the first order. The example provides no authority to approve a reassignment. A consumer with that authority can define its own explicit decision rule. For conflicting promises, a later consistent set on the same line and confirmation date needs at least as many observations as the original dispute. The export lacks individual promise IDs, so this checks multiplicity and agreement, not the identity of each promise over time.
- Reconciliation policy 2 retains the event IDs behind each disputed balance. Removing a transfer from both journals can make the replacement totals agree while leaving the earlier finding open. An event is verified only when the two complete histories agree on it. Separate positive checks link representable totals to their contributing rows.
- A complete closing export can establish zero for an absent bin in a comparison. If no current input names the bin at all, the review has no row to cite for an earlier discrepancy there. Supply the independent zero count to confirm the old finding. The walkthrough shows this in the correction from six in C to six in B and zero in C.
- Comparison version 2 recomputes outstanding requirements from the oldest report. Earlier development bundles that recorded the correct finding but omitted its carry-forward information are checked without rewriting them. A missing finding, changed policy, older report without coverage counts or inconsistent history fails verification or linking. Keep the original exports and rebuild a separate chain with the same current reader and policy.
- A numeric, formula or error value in a movement ID is identified by its own location. Its display string cannot join it to a text movement or confirm its correction. To establish an identity after repair, inspect the new text and the original evidence.

## Larger files

```python
from io import BytesIO
from import_diagnostics import stage_transfers

with stage_transfers("examples/01-multiline-mismatch") as stage:
    output = BytesIO()  # Use a binary file or stream for large outputs.
    counts = stage.write_compact(output)
    detail = stage.explain("0007")
    assert counts["issues"] == 1 and detail.status == "review"
```

The spool scans to the end before returning an index, groups in first-seen order and stages the two compact arrays before writing. Temporary storage is cleaned up on context exit, including ordinary exceptions. SQLite can use additional system temporary space for sorting. Do not consume an interrupted output. Start a new run from the unchanged source. For partial investigation use `inspect_movement(folder, "0007")`, which records a reliable prefix and the failure without certifying movements from it. A selected report records its projection and the number scanned. The ordinary rich reader and an entire selected group must fit in memory. See [how to check a generated transfer workload](development.md#optional-checks).
