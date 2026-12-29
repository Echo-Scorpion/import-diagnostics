"""Format-independent observations. A complete scan can still have bad values."""

from __future__ import annotations

import json
import math
import sys
from collections.abc import Callable, Iterable, Mapping
from copy import deepcopy
from dataclasses import asdict, dataclass, field, replace
from hashlib import sha256
from pathlib import Path
from types import MappingProxyType
from typing import Any

Scalar = str | int | float | bool | None
Converters = Mapping[str, Callable[[str], Scalar]]
VERSION = "import-diagnostics/v1"
_EMPTY_DETAILS = MappingProxyType({})


def fingerprint(value: object) -> str:
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()
    return sha256(encoded).hexdigest()


@dataclass(frozen=True, slots=True)
class Cell:
    raw: str | None
    value: Scalar
    state: str = "value"
    address: str | None = None
    details: Mapping[str, Scalar] = field(default_factory=dict)

    def __post_init__(self):
        object.__setattr__(
            self, "details", MappingProxyType(dict(self.details)) if self.details else _EMPTY_DETAILS
        )

    def export(self):
        item = {"raw": self.raw, "value": self.value, "state": self.state}
        if self.address is not None:
            item["address"] = self.address
        if self.details:
            item["details"] = dict(self.details)
        return item


def fits_json_integer(value: int) -> bool:
    """Check the runtime's decimal output limit without changing global settings."""
    if value.bit_length() <= sys.int_info.str_digits_check_threshold:
        return True
    try:
        str(value)
    except ValueError:
        return False
    return True


def convert(raw: str | None, converter: Callable | None = None, **kwargs) -> Cell:
    if raw is None or raw == "":
        return Cell(raw, None, "blank", **kwargs)
    try:
        value = converter(raw) if converter else raw
    except ValueError:
        return Cell(raw, None, "invalid", **kwargs)
    if isinstance(value, float) and not math.isfinite(value):
        return Cell(raw, None, "invalid", **kwargs)
    if type(value) is int and not fits_json_integer(value):
        return Cell(raw, None, "invalid", **kwargs)
    if type(value) not in (str, int, float, bool):
        raise TypeError("Converters must return a JSON scalar or raise ValueError.")
    return Cell(raw, value, **kwargs)


@dataclass(frozen=True, slots=True)
class Origin:
    record: int
    start: int | None = None
    end: int | None = None
    offset: int | None = None

    def export(self):
        return {k: v for k, v in asdict(self).items() if v is not None}


@dataclass(frozen=True, slots=True)
class Reference:
    source: str
    record: int
    role: str
    fields: tuple[str, ...]
    _row: Record = field(repr=False)

    def export(self):
        return {
            "source": self.source,
            "record": self.record,
            "role": self.role,
            "fields": list(self.fields),
        }


@dataclass(frozen=True, slots=True)
class Record:
    source: str
    origin: Origin
    cells: Mapping[str, Cell]

    def __post_init__(self):
        object.__setattr__(self, "cells", MappingProxyType(dict(self.cells)))

    @property
    def raw(self) -> dict[str, str]:
        return {key: c.raw if c.raw is not None else "" for key, c in self.cells.items()}

    def value(self, key: str) -> Scalar:
        return self.cells[key].value

    def ref(self, role: str, *fields: str) -> Reference:
        if not role.strip():
            raise ValueError("Give each contribution a nonblank role.")
        columns = fields or tuple(self.cells)
        if not columns or len(set(columns)) != len(columns):
            raise ValueError("Cite a nonempty set of distinct fields.")
        for name in columns:
            if name not in self.cells:
                raise KeyError(f"Unknown field {name!r} in {self.source}")
        return Reference(self.source, self.origin.record, role, tuple(columns), self)

    def export(self):
        return {**self.origin.export(), "cells": {k: c.export() for k, c in self.cells.items()}}


@dataclass(frozen=True, slots=True)
class Problem:
    code: str
    message: str
    record: int | None = None
    start: int | None = None
    end: int | None = None
    field: str | None = None
    address: str | None = None
    offset: int | None = None

    def export(self):
        return {k: v for k, v in asdict(self).items() if v is not None}


@dataclass(slots=True)
class Scan:
    name: str
    file: str
    kind: str
    profile: dict = field(default_factory=dict)
    digest: str | None = None
    state: str = "reading"
    rows: list[Record] = field(default_factory=list)
    problems: list[Problem] = field(default_factory=list)

    @property
    def complete(self) -> bool:
        return self.state == "complete"

    def fail(self, code: str, message: str, *, state: str = "invalid", **location) -> Scan:
        self.state = state
        self.problems.append(Problem(code, message, **location))
        return self

    def load(self, path: Path) -> bytes | None:
        """Small-source readers digest and parse exactly the same bytes."""
        try:
            raw = path.read_bytes()
        except FileNotFoundError:
            self.fail("missing", "Supply the missing export.", state="missing")
            return None
        except OSError as error:
            self.fail("unreadable", f"Cannot open the export ({error.strerror}).")
            return None
        self.digest = sha256(raw).hexdigest()
        return raw

    def finish(self) -> Scan:
        if self.state == "reading":
            self.state = "complete"
        return self

    def export(self):
        return {
            "file": self.file,
            "kind": self.kind,
            "sha256": self.digest,
            "profile": self.profile,
            "state": self.state,
            "rows": [r.export() for r in self.rows],
            "problems": [p.export() for p in self.problems],
        }


class Report:
    """References are local to one immutable exported revision, never just a filename."""

    def __init__(
        self,
        workflow: str,
        scans: Iterable[Scan],
        *,
        policy: str = "1",
        packet: str = "",
        settings: dict | None = None,
    ):
        self.workflow = workflow
        self.policy = policy
        self.packet = packet
        self.settings = deepcopy(settings or {})
        self.sources: dict[str, Scan] = {}
        self.issues: list[dict] = []
        self.results: list[dict] = []
        self.checks: list[dict] = []
        self.excluded: list[dict] = []
        self.summary: dict[str, Any] = {}
        self.gaps: list[str] = []
        self._index: dict[tuple[str, int], Record] = {}
        for scan in scans:
            if not scan.name or scan.name in self.sources:
                raise ValueError("Use a distinct, nonempty name for every input.")
            # Keep row identity, but detach the completed observation from the
            # mutable reader and from any later reuse of the same filename.
            self.sources[scan.name] = replace(
                scan, profile=deepcopy(scan.profile), rows=list(scan.rows), problems=list(scan.problems)
            )
            for row in scan.rows:
                key = (scan.name, row.origin.record)
                if key in self._index or row.source != scan.name:
                    raise ValueError(f"Ambiguous record identity in {scan.name}")
                self._index[key] = row
            for problem in scan.problems:
                row = self._index.get((scan.name, problem.record))
                evidence = []
                if row is not None and problem.field in row.cells:
                    evidence.append(row.ref("source field", problem.field).export())
                self.issues.append(
                    {
                        "subject": scan.name,
                        "code": problem.code,
                        "message": problem.message,
                        "location": {"source": scan.name, **problem.export()},
                        "evidence": evidence,
                    }
                )
        if not self.sources:
            raise ValueError("Declare at least one input.")

    @property
    def complete(self) -> bool:
        return not self.gaps and all(source.complete for source in self.sources.values())

    def withhold(self, reason: str) -> None:
        """A caller can require evidence beyond a structurally complete read."""
        if self.results or self.checks:
            raise ValueError("Establish coverage before deciding any result.")
        if reason not in self.gaps:
            self.gaps.append(reason)

    @property
    def status(self) -> str:
        if not self.complete:
            return "incomplete"
        return "review" if self.issues else "ok"

    def _evidence(self, refs: tuple[Reference, ...]):
        for ref in refs:
            row = self._index.get((ref.source, ref.record))
            if row is not ref._row or row is None or not all(k in row.cells for k in ref.fields):
                raise ValueError("The evidence does not resolve to a record in this report.")
        return [r.export() for r in refs]

    def issue(
        self,
        code: str,
        subject: str,
        message: str,
        *refs: Reference,
        context: dict | None = None,
        identity: tuple[str, ...] = (),
        required_checks: tuple[tuple[str, ...], ...] = (),
    ) -> None:
        item = {"subject": subject, "code": code, "message": message, "evidence": self._evidence(refs)}
        if context:
            item["context"] = deepcopy(context)
        if identity:
            item["identity"] = list(identity)
        if required_checks:
            item["required_checks"] = [list(key) for key in required_checks]
        self.issues.append(item)

    def exclude(self, reason: str, *refs: Reference) -> None:
        """Explain the role of a row deliberately omitted from a calculation."""
        if not reason.strip() or not refs:
            raise ValueError("An exclusion needs a reason and evidence.")
        self.excluded.append({"reason": reason, "evidence": self._evidence(refs)})

    def confirm(self, identity: tuple[str, ...], *refs: Reference) -> None:
        """Record a verified sub-check, independently of the aggregate outcome."""
        if not refs or not identity or not self.complete:
            raise ValueError("Confirmation needs a key, evidence and a complete review.")
        self.checks.append({"identity": list(identity), "evidence": self._evidence(refs)})

    def result(
        self, subject: str, values: dict, *refs: Reference, identity: tuple[str, ...] = ()
    ) -> None:
        if not self.complete:
            raise ValueError("A partial scan cannot authorize final decisions.")
        if not refs:
            raise ValueError("Each result needs source evidence.")
        item = {"subject": subject, "values": deepcopy(values), "evidence": self._evidence(refs)}
        if identity:
            item["identity"] = list(identity)
        self.results.append(item)

    def to_dict(self) -> dict:
        data = {
            "format": VERSION,
            "workflow": self.workflow,
            "policy": self.policy,
            "packet": self.packet,
            "settings": self.settings,
            "status": self.status,
            "complete": self.complete,
            "gaps": self.gaps,
            "summary": self.summary,
            "sources": {k: v.export() for k, v in self.sources.items()},
            "issues": self.issues,
            "results": self.results,
            "checks": self.checks,
            "excluded": self.excluded,
        }
        return {"revision": fingerprint(data), **deepcopy(data)}
