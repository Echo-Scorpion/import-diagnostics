"""Bounded-memory path for an unsorted transfer packet. Only temporary local files."""

import json
import sqlite3
from codecs import lookup
from contextlib import closing, contextmanager
from dataclasses import dataclass
from hashlib import sha256
from io import BufferedReader, RawIOBase, TextIOWrapper
from pathlib import Path
from shutil import copyfileobj
from tempfile import TemporaryDirectory, TemporaryFile

from .csvio import StructuralError, encoding_problem, header_names, iter_csv
from .model import Origin, Problem, Record, Scan, convert
from .transfer_review import explain_transfers, positive
from .transfers import FIELDS, accepted, canonical_count, classify, group_error


class _DigestReader(RawIOBase):
    def __init__(self, source, encoding):
        self.source = source
        self.digest = sha256()
        self.codec = lookup(encoding).name
        self._tail = b""
        self._read = 0

    def readable(self):
        return True

    def readinto(self, buffer):
        size = self.source.readinto(buffer)
        chunk = memoryview(buffer)[:size]
        self.digest.update(chunk)
        if size:
            data = self._tail + chunk
            problem = encoding_problem(data, self.codec, self._read - len(self._tail))
            if problem:
                raise StructuralError(problem)
            self._tail = data[-3:]
            self._read += size
        return size


@dataclass(slots=True)
class _Leg:
    origin: Origin
    raw: dict


def _dump(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()


def _inputs(stream, names, delimiter):
    for position, values in iter_csv(stream, names, delimiter):
        yield (
            position.record,
            position.start,
            position.end,
            *values,
            int(canonical_count(values[4]) is None),
        )


class StagedTransfers:
    """A read-only view of one complete, digested scan inside stage_transfers()."""

    def __init__(self, db, path, profile, digest, rows, problem=None):
        self._db, self._path = db, path
        self._profile = profile
        self.digest, self.rows = digest, rows
        self.problem = problem

    def _legs(self, movement):
        for record, start, end, *values in self._db.execute(
            """SELECT record,start,end,movement,leg,part,location,qty,label
               FROM legs WHERE movement=? ORDER BY record""",
            (movement,),
        ):
            yield _Leg(Origin(record, start, end), dict(zip(FIELDS, values)))

    def explain(self, movement: str, *, packet=""):
        """Materialize just one group for a rich report with original coordinates."""
        scan = Scan("transfers", "transfers.csv", "csv", self._profile.copy(), self.digest)
        scan.profile.update(selection={"field": "movement", "equals": movement}, records_read=self.rows)
        for leg in self._legs(movement):
            cells = {
                key: convert(text, positive if key == "qty" else None) for key, text in leg.raw.items()
            }
            scan.rows.append(Record(scan.name, leg.origin, cells))
        if self.problem:
            scan.problems.append(self.problem)
            scan.state = "missing" if self.problem.code == "missing" else "invalid"
        elif not scan.rows:
            raise KeyError(f"No transfer with movement ID {movement!r}.")
        report = explain_transfers(scan.finish(), packet=packet)
        report.settings["movement"] = movement
        report.summary["records_scanned"] = self.rows
        if self.problem:
            last = self._db.execute(
                "SELECT record,start,end FROM legs ORDER BY record DESC LIMIT 1"
            ).fetchone()
            report.summary["last_reliable"] = Origin(*last).export() if last else None
        return report

    def _write_issue(self, stream, movement, code):
        stream.write(b'{"movement":' + _dump(movement) + b',"code":' + _dump(code) + b',"rows":[')
        # Even a single enormous, repeated ID must not form a Python list.
        rows = self._db.execute(
            "SELECT record,start,end FROM legs WHERE movement=? ORDER BY record", (movement,)
        )
        for i, (record, start, end) in enumerate(rows):
            if i:
                stream.write(b",")
            stream.write(_dump({"record": record, "start": start, "end": end}))
        stream.write(b"]}")

    def write_compact(self, stream):
        """Write UTF-8 bytes with the exact transfer contract. Stage both arrays before emission."""
        if self.problem:
            raise StructuralError(self.problem)
        passed = flagged = 0
        with TemporaryFile(dir=self._path) as good, TemporaryFile(dir=self._path) as bad:
            groups = self._db.execute(
                "SELECT movement, count(*), max(bad) FROM legs GROUP BY movement ORDER BY min(record)"
            )
            for movement, size, invalid in groups:
                code = group_error(size, invalid)
                if not code:
                    pair = list(self._legs(movement))  # exactly two members
                    code = classify(pair)
                if code:
                    if flagged:
                        bad.write(b",")
                    self._write_issue(bad, movement, code)
                    flagged += 1
                else:
                    if passed:
                        good.write(b",")
                    good.write(_dump(accepted(pair)))
                    passed += 1
            staged_bytes = good.tell() + bad.tell() + (self._path / "groups.sqlite").stat().st_size
            good.seek(0)
            bad.seek(0)
            stream.write(b'{"status":' + _dump("review" if flagged else "ok") + b',"accepted":[')
            copyfileobj(good, stream, 128 * 1024)
            stream.write(b'],"issues":[')
            copyfileobj(bad, stream, 128 * 1024)
            stream.write(b"]}\n")
        return {
            "records": self.rows,
            "accepted": passed,
            "issues": flagged,
            "input_sha256": self.digest,
            "staged_bytes": staged_bytes,
        }


def stage_transfers(directory, *, scratch=None, encoding="utf-8-sig", delimiter=",", columns=None):
    """Index the entire input before yielding. Temp files are discarded on success or failure."""
    return _stage(directory, scratch=scratch, encoding=encoding, delimiter=delimiter, columns=columns)


def inspect_movement(
    directory,
    movement: str,
    *,
    packet="",
    scratch=None,
    encoding="utf-8-sig",
    delimiter=",",
    columns=None,
):
    """Inspect one ID, preserving its reliable prefix on input damage without issuing a verdict."""
    with _stage(
        directory, scratch=scratch, encoding=encoding, delimiter=delimiter, columns=columns, recover=True
    ) as index:
        return index.explain(movement, packet=packet)


@contextmanager
def _stage(directory, *, scratch, encoding, delimiter, columns, recover=False):
    path = Path(directory) / "transfers.csv"
    names = header_names(FIELDS, columns)
    if len(delimiter) != 1 or delimiter in '\r\n"':
        raise ValueError("Choose one non-quote field separator.")
    profile = {"encoding": encoding, "delimiter": delimiter, "columns": dict(zip(FIELDS, names))}
    with TemporaryDirectory(prefix="import-diagnostics-", dir=scratch) as work:
        folder = Path(work)
        with closing(sqlite3.connect(folder / "groups.sqlite")) as db:
            db.executescript("""
                PRAGMA temp_store=FILE;
                PRAGMA cache_size=-2048;
                PRAGMA mmap_size=0;
                CREATE TABLE legs(
                    record INTEGER PRIMARY KEY, start INTEGER, end INTEGER,
                    movement TEXT, leg TEXT, part TEXT, location TEXT, qty TEXT, label TEXT, bad INTEGER
                );
            """)
            problem = None
            try:
                source = path.open("rb", buffering=0)
            except FileNotFoundError:
                if not recover:
                    raise
                yield StagedTransfers(
                    db, folder, profile, None, 0, Problem("missing", "Supply the missing export.")
                )
                return
            with source:
                reader = _DigestReader(source, encoding)
                with TextIOWrapper(BufferedReader(reader), encoding=encoding, newline="") as text:
                    try:
                        db.executemany(
                            "INSERT INTO legs VALUES(?,?,?,?,?,?,?,?,?,?)",
                            _inputs(text, names, delimiter),
                        )
                    except (StructuralError, UnicodeError) as error:
                        if not recover:
                            raise
                        if isinstance(error, StructuralError):
                            problem = error.problem
                        else:
                            offset = (
                                source.tell() - len(error.object) + error.start
                                if isinstance(error, UnicodeDecodeError)
                                else 0
                            )
                            problem = Problem("encoding", f"Cannot decode as {encoding}.", offset=offset)
                        # Hash any remaining bytes without parsing past a damaged record.
                        while remaining := source.read(128 * 1024):
                            reader.digest.update(remaining)
            count = db.total_changes
            db.execute("CREATE INDEX by_movement ON legs(movement,record,bad)")
            db.commit()
            db.execute("PRAGMA query_only=ON")
            yield StagedTransfers(db, folder, profile, reader.digest.hexdigest(), count, problem)
