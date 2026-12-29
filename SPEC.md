# Transfer imports with source evidence

The [transfer adapter](app.py) uses the [CSV module](prototype/table_evidence.py) alongside the [change and supplier examples](prototype/review_import.py). Its job ends when it can identify an unambiguous transfer or show the conflicting records to a reviewer. It never posts stock.

## Input

Each case contains `transfers.csv`. The six required headers are `movement`, `leg`, `part`, `location`, `qty` and `label`. Preserve all IDs as text, including case, leading zeroes and punctuation. The label is descriptive and can contain commas or newlines. The supplied IDs are nonblank.

Read with `newline=""` and a real CSV parser. The header is logical record 1. For every subsequent record store its logical number and inclusive physical start and end line numbers, all one-based. An empty table with a valid header has no transfers. Malformed headers or broken CSV are structural errors.

## Grouping and validation

Group by exact movement ID in first-seen order. A movement deliberately repeats. Pass no uniqueness key to the prototype reader. Read quantity as raw text first so one bad count cannot discard every movement in a table. Apply the following tests to the full group in order. Emit its first applicable issue.

| Code | Condition |
| --- | --- |
| `invalid_quantity` | Any quantity is blank, zero or contains anything outside ASCII digits 0 through 9. Leading zeroes are valid. |
| `leg_count` | The group has a missing leg, two legs in the same direction or more than two rows. Exactly one `out` and one `in` are required. |
| `part_mismatch` | The part identifiers differ. |
| `same_location` | Source and destination are the same. |
| `quantity_mismatch` | The parsed positive integer counts differ. |

The whole movement goes to review on error. Preserve unrelated accepted movements. Two opposing transfers remain two independent decisions even if their net change is zero.

## Output

Return `status` equal to `review` if there are any issues, otherwise `ok`. Include both arrays even when empty. Keep first-seen group order within each array.

- `accepted` entries contain `movement`, `part`, `source`, `destination`, integer `qty` and `records`. Record numbers are ordered by business role, outgoing then incoming.
- `issues` entries contain `movement`, `code` and `rows`. Include every contributing row in file order as `{record, start, end}`, including the correct leg of a conflicting pair.

## Check by hand

[Movement 0007](examples/01-multiline-mismatch/transfers.csv) sends five hinges and receives four. The outgoing label spans two physical lines. Show record 2 on lines 2–3 and record 3 on line 4. The second case lists the incoming leg first, so its accepted record list is `[3, 2]`.

## Integration

The root adapter imports from `prototype.table_evidence` for small packets and uses temporary SQLite staging at 8 MiB and above. The installed `compact` command always uses staging. The [original reader and examples](prototype/README.md) also work on their own. Run their original tests after any change.

This contract covers the supplied CSV profile. See [reader limits](docs/format.md#counts-at-the-limits-of-the-host) for counts that cannot be serialized, and the separate workbook and DBF readers for native positions.

## CLI and acceptance checks

The command `python app.py` takes one directory argument, which may be an absolute path containing spaces. Read only that packet’s input files. The directory name is arbitrary. Preserve its contents and send exactly one UTF-8 JSON object to stdout. Send ordinary diagnostics to stderr. Return zero for every specified outcome, including review findings and modeled invalid inputs. Use a nonzero status with a clear message for structural or runtime errors outside the profile.

From the library root, `python verify.py --run python app.py` runs the implementation on fresh copies of all 11 inputs. The checker compares key presence, JSON types, values and array order. Object key order and whitespace do not matter. Each tiny example has a 30-second timeout. `python verify.py` by itself checks readability only. See [all verification commands](docs/development.md).

[Independent transfer tests](tests/test_transfers.py) cover two IDs that differ only by leading zeros, a reversed pair and a quoted newline before the other pair. The counts and line spans must stay correct.
