# CSV import diagnostics for manufacturing

Two importers need to tell a reviewer exactly which source records are in conflict. For a bill of materials, the key is **parent and position**. Two rails may legitimately use the same part. For purchased material, the key is **receipt ID**. Two receipts may legitimately belong to the same purchase line.

This standalone CSV prototype shares a reader across two examples. The data is fictional. Run the commands from this folder.

## Try it

Use Python 3.13 or 3.14. Only the standard library is required. On Windows `py -3.13` also works in place of `python`.

```powershell
python trial.py
python -m unittest -v
python review_import.py change examples/duplicate-slot
python review_import.py supplier examples/duplicate-receipt
python review_import.py supplier examples/clean-supplier
```

[The trial](trial.py) prints one comparison per input folder. The last line should read `13/13 packets matched. 46 CSV files. 4 packets with findings.` The unit suite separately exercises 18 behaviors, including multiline records and malformed files. Each command that checks one input folder prints JSON. A successful check can report findings with exit code zero. An unreadable input file is an execution error.

| Sample | What the reviewer sees |
| --- | --- |
| [Duplicate position](examples/duplicate-slot/assemblies.csv) | Records 2 and 11 both declare the left slot of CART-A. Check both entries. |
| [Undefined component](examples/unknown-part/assemblies.csv) | Record 9 refers to a child missing from both stock and assembly definitions. |
| [Clearance date](examples/early-clearance/receipts.csv) | Record 2 says the receipt cleared before it arrived. |
| [Repeated receipt](examples/duplicate-receipt/receipts.csv) | Records 2 and 3 refer to the same receipt. |
| [Valid repeated component](examples/clean-change/assemblies.csv) | Two positions can share a child. The quoted part identifier `0007,CLIP` remains intact. |
| [Pending inspection](examples/clean-supplier/receipts.csv) | A blank clearance date is a valid pending state. |

## What to share

[table_evidence.py](table_evidence.py) is the reusable part. It has no knowledge of assemblies, purchase orders, stock allocation or supplier scoring. A caller supplies a column parser for each header and an optional compound key. Both consumers use the same reader. Adding the supplier example takes three table definitions and one comparison of arrival and clearance dates.

```python
from pathlib import Path
from table_evidence import read_table

table = read_table(
    Path("examples/duplicate-slot/assemblies.csv"),
    {"parent": str, "slot": str, "child": str, "qty": int},
    unique=("parent", "slot"),
)
issue, = table.issues
assert issue.columns == ("parent", "slot")
assert [source.record for source in issue.sources] == [2, 11]
```

[review_import.py](review_import.py) keeps stricter application parsers, domain-specific error names and business checks outside the shared module. A conversion that raises `ValueError` becomes a field issue. The file must have exactly the declared headers in any order. Every record gets a logical number and physical start and end lines. The header is record 1. A quoted multiline field can span several lines. Duplicates are grouped by the converted key, including every matching record. Invalid tables return issues and withhold all rows. Clean rows retain raw cell strings and parsed values separately.

## Evidence and limits

The 13 synthetic packets cover selected engineering and supplier checks. Four produce the findings shown above. The other nine pass these checks. This prototype does no planning, stock allocation or supplier scoring. It cannot certify an import or establish engineering time saved.

The reader loads each small UTF-8 table into memory. Keep the packet identity alongside the source filename. The [main library](../README.md) adds native workbook and DBF positions, cross-file decisions and linked reviews. Its [transfer rules](../SPEC.md) deliberately allow repeated movement IDs.
