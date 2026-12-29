"""Render a self-contained, data-only offline review. All source text is escaped."""

import json
from base64 import b64encode
from hashlib import sha256
from html import escape
from importlib.resources import files


def _e(value):
    if value is None:
        return "Unknown"
    return escape(str(value))


def _title(key):
    return _e(key.replace("_", " ").capitalize())


def _pairs(values):
    if not values:
        return ""
    items = []
    for key, value in values.items():
        if isinstance(value, (dict, list)):
            value = json.dumps(value, ensure_ascii=False)
        items.append(f"<div><dt>{_title(key)}</dt><dd>{_e(value)}</dd></div>")
    return '<dl class="facts">' + "".join(items) + "</dl>"


def _place(table, row):
    bits = [_e(table["file"])]
    if table["kind"] == "xlsx":
        bits.append(_e(table["profile"]["sheet"]))
    if "record" in row:
        term = "Row" if table["kind"] == "xlsx" else "Record"
        bits.append(f"{term} {_e(row['record'])}")
    if "start" in row:
        start = row["start"]
        end = row.get("end", start)
        bits.append(f"Line {start}" if start == end else f"Lines {start}–{end}")
    if "offset" in row:
        bits.append(f"Byte {_e(row['offset'])}")
    if "address" in row:
        bits.append(_e(row["address"]))
    if "field" in row:
        bits.append(_e(row["field"]))
    return " · ".join(bits)


def _value(cell):
    if cell is None:
        return '<span class="muted">No cell</span>'
    raw, value, state = cell["raw"], cell["value"], cell["state"]
    shown = f'<bdi class="raw">{_e(raw)}</bdi>' if raw is not None else ""
    if state == "blank":
        return '<span class="flag">Blank</span>'
    if state != "value":
        shown += f' <span class="flag">{_title(state)}</span>'
    elif str(value) != raw:
        shown += f' <span class="typed">→ {_e(value)}</span>'
    details = cell.get("details", {})
    if "cached" in details:
        shown += f" <small>Stored {_e(details['cached'])} · freshness unknown</small>"
    if "merged" in details:
        shown += f" <small>Merged {_e(details['merged'])}</small>"
    if "number_format" in details and state == "untrusted":
        shown += f" <small>Format {_e(details['number_format'])}</small>"
    return shown


def _field(key, cell, source):
    label = (source["profile"].get("columns") or {}).get(key, key)
    if "address" in cell:
        label += " · " + cell["address"]
    elif "offset" in cell.get("details", {}):
        label += f" · Byte {cell['details']['offset']}"
    return f"<div><dt>{_e(label)}</dt><dd>{_value(cell)}</dd></div>"


def _trace(ref, sources, index):
    name = ref["source"]
    row = index[name, ref["record"]]
    source = sources[name]
    keys = list(ref["fields"])
    if ref["role"] in ("out", "in"):
        keys.extend(k for k in ("qty", "part", "location") if k in row["cells"] and k not in keys)
    primary = [_field(key, row["cells"][key], source) for key in keys]
    others = [_field(key, cell, source) for key, cell in row["cells"].items() if key not in keys]
    more = ""
    role = {"out": "Outgoing", "in": "Incoming"}.get(ref["role"], ref["role"])
    if others:
        more = (
            f'<details><summary aria-label="Other fields for {_e(role)}, {_place(source, row)}">'
            'Other fields</summary><dl class="cells">' + "".join(others) + "</dl></details>"
        )
    return (
        f'<section class="trace"><div class="trace-head"><b>{_e(role)}</b>'
        f'<span>{_place(source, row)}</span></div><dl class="cells">'
        + "".join(primary)
        + "</dl>"
        + more
        + "</section>"
    )


def _entry(item, sources, index):
    finding = "code" in item
    title = _title(item["code"]) if finding else "Result"
    subject = _e(item["subject"]) or "Blank ID"
    message = f"<p>{_e(item['message'])}</p>" if finding else ""
    location = item.get("location")
    if location:
        message += f'<p class="where">{_place(sources[location["source"]], location)}</p>'
    values = _pairs(item.get("context") if finding else item["values"])
    refs = "".join(_trace(r, sources, index) for r in item["evidence"])
    if len(item["evidence"]) == 2 and {r["role"] for r in item["evidence"]} == {"out", "in"}:
        refs = '<div class="paired">' + refs + "</div>"
    return (
        f"<article data-entry><header><h3><bdi>{subject}</bdi>"
        f"<span>{title}</span></h3>{message}{values}</header>{refs}</article>"
    )


def render_finding(data, position=0):
    """Render one validated finding as a static HTML fragment."""
    from .contract import EvidenceIndex

    index = EvidenceIndex(data)
    item = data["issues"][position]
    rows = {(r["source"], r["record"]): index.locate(r)[1] for r in item["evidence"]}
    return _entry(item, data["sources"], rows)


def _inventory(name, sources, index, exclusions):
    source = sources[name]
    profile = source["profile"]
    head = " · ".join(
        (_e(source["kind"].upper()), _e(source["state"]), str(len(source["rows"])) + " records shown")
    )
    details = _e(json.dumps(profile, ensure_ascii=False, indent=2))
    omitted = []
    for item in exclusions:
        for ref in item["evidence"]:
            if ref["source"] == name:
                omitted.append(f"<p>{_e(item['reason'])}</p>" + _trace(ref, sources, index))
    extra = ""
    if omitted:
        extra = (
            f"<details><summary>Excluded from calculations ({len(omitted)})</summary>"
            + "".join(omitted)
            + "</details>"
        )
    return (
        f"<article data-entry><header><h3>{_e(source['file'])}<span>{_e(name)}</span></h3>"
        f'<p>{head}</p><p class="hash">SHA-256 · {_e(source["sha256"])}</p>'
        f"{extra}<details><summary>Reading settings</summary><pre>{details}</pre></details></header></article>"
    )


def _changes(changes):
    if not changes.get("previous"):
        return ""
    previous = _e(changes["previous"])
    intro = (
        f'<p><a href="../{previous}/review.html">Open previous review</a> · '
        '<a href="changes.json">Change data</a></p>'
        "<p>Cells are compared at the same position. Check for inserted or reordered rows.</p>"
    )
    events = []
    for pending in changes.get("pending_checks", []):
        for name, *parts in pending["missing_checks"]:
            label = _title(name.replace("-", " "))
            details = " · ".join([label, *map(_e, parts)])
            events.append(
                f'<p class="where"><b>Needs evidence</b> · {_e(pending["subject"])} · {details}</p>'
            )
    for key in ("cleared", "unverified", "new", "unchanged"):
        for issue in changes.get(key, []):
            where = ""
            if "location" in issue:
                loc = issue["location"]
                parts = [f"Record {_e(loc['record'])}"] if "record" in loc else []
                parts.extend(_e(loc[k]) for k in ("field", "address") if k in loc)
                if "offset" in loc:
                    parts.append(f"Byte {_e(loc['offset'])}")
                if parts:
                    where = " · " + " · ".join(parts)
            events.append(
                f"<p><b>{_title(key)}</b> · {_e(issue['subject'])} · {_title(issue['code'])}{where}</p>"
            )
    for change in changes["sources"]:
        events.append(
            f"<p>{_e(change['source'])} · {_e(change['before']['state'])} → "
            f"{_e(change['after']['state'])} · source changed</p>"
        )
    for cell in changes["cells"]:
        address = (cell["after"] or cell["before"]).get("address")
        position = _e(address) if address else f"Record {_e(cell['record'])}"
        events.append(
            f"<article data-entry><header><h3>{_e(cell['source'])}"
            f"<span>{position} · {_e(cell['field'])}</span></h3>"
            f'<dl class="facts"><div><dt>Previous</dt><dd>{_value(cell["before"])}</dd></div>'
            f"<div><dt>Current</dt><dd>{_value(cell['after'])}</dd></div></dl></header></article>"
        )
    return intro + "".join(events)


def render_review(data, changes):
    """Every section is available without scripts. JavaScript adds search and filters."""
    assets = files("import_diagnostics").joinpath("assets")
    style = assets.joinpath("review.css").read_text(encoding="utf-8")
    script = assets.joinpath("review.js").read_text(encoding="utf-8")
    digest = b64encode(sha256(script.encode()).digest()).decode()
    sources = data["sources"]
    index = {(key, row["record"]): row for key, table in sources.items() for row in table["rows"]}
    status = data["status"]
    n, results = len(data["issues"]), len(data["results"])
    headline = {
        "review": "1 finding needs review" if n == 1 else f"{n} findings need review",
        "ok": "No findings" if index else "No data records",
        "incomplete": "Coverage incomplete",
    }[status]
    subtitle = {
        "review": "Check the source records before correcting the export.",
        "ok": "The selected records passed the configured checks."
        if index
        else "The selected exports contain no data rows.",
        "incomplete": "Confirm the inputs and run the review again. No final results are available.",
    }[status]
    revision = _e(data["revision"])
    workflow = _title(data["workflow"])
    packet = " · " + _e(data["packet"]) if data["packet"] else ""
    facts = {**data["settings"], **data["summary"]}
    if facts.get("journals") == "agree":
        facts["first_divergence"] = "None found"
    if "as_of" in facts and facts["as_of"] is None:
        facts["as_of"] = "All dates"
    if isinstance(facts.get("excluded"), list):
        facts["excluded"] = len(facts["excluded"])
    summary = _pairs(facts)
    gaps = "".join(f'<p class="where">{_e(g)}</p>' for g in data["gaps"])
    note = f'<p class="note">{_e(changes["note"])}</p>' if changes.get("note") else ""
    unverified = len(changes.get("unverified", []))
    missing_checks = any(item["missing_checks"] for item in changes.get("pending_checks", []))
    if unverified:
        warning = (
            "1 earlier finding remains unverified"
            if unverified == 1
            else f"{unverified} earlier findings remain unverified"
        )
        if status == "ok":
            headline = warning
            subtitle = "This export has no new findings. Check the missing evidence before treating the earlier review as resolved."
        else:
            gaps += f'<p class="where"><strong>{warning}.</strong> See Changes.</p>'
    elif missing_checks:
        gaps += '<p class="where"><strong>Earlier evidence is missing.</strong> See Changes.</p>'
    sections = [
        ("findings", "Findings", n, "".join(_entry(i, sources, index) for i in data["issues"])),
        ("results", "Results", results, "".join(_entry(i, sources, index) for i in data["results"])),
        (
            "sources",
            "Sources",
            len(sources),
            "".join(_inventory(k, sources, index, data.get("excluded", [])) for k in sources),
        ),
    ]
    if changes.get("previous"):
        sections.append(("changes", "Changes", len(changes["cells"]), _changes(changes)))
    selected = "findings" if n else ("results" if results else "sources")
    if unverified and status == "ok":
        selected = "changes"
    buttons, panels = [], []
    for key, name, count, body in sections:
        pressed = "true" if key == selected else "false"
        buttons.append(
            f'<button type="button" aria-pressed="{pressed}" aria-controls="{key}">'
            f"{name} <span>{count}</span></button>"
        )
        empty = f'<p class="empty">No {name.lower()} in this review.</p>'
        panels.append(f'<section id="{key}" class="panel"><h2>{name}</h2>{body or empty}</section>')
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'sha256-{digest}'; base-uri 'none'; form-action 'none'">
<title>{workflow}{packet} · Import Diagnostics</title><style>{style}</style></head>
<body class="{status}{" unresolved" if unverified or missing_checks else ""}"><a class="skip" href="#review">Skip to evidence</a>
<div class="brand"><div class="wrap"><strong><svg aria-hidden="true" width="26" height="26" viewBox="0 0 26 26">
<rect width="26" height="26" rx="5" fill="#b6f2e2"/><path d="M5 6h16M5 13h8M5 20h16M17 11l2 2 4-5" fill="none" stroke="#123433" stroke-width="2"/></svg>
Import Diagnostics</strong><a href="report.json">Report JSON <span aria-hidden="true">↗</span></a></div></div>
<main class="wrap">
<section class="intro"><div class="eyebrow">{workflow}{packet}</div>
<h1>{headline}</h1><p>{subtitle}</p>{gaps}{note}{summary}</section>
<div id="review" tabindex="-1">
<div class="controls" hidden><div role="group" aria-label="Show section">{"".join(buttons)}</div>
<label><span class="sr">Search evidence</span><input type="search" aria-label="Search evidence" placeholder="Search ID, field or file"></label></div>
<p role="status" aria-live="polite" id="matches"></p>
{"".join(panels)}</div>
<footer><span>Offline review · Read only</span><span class="hash">Revision {revision}</span></footer>
</main><script>{script}</script></body></html>"""
