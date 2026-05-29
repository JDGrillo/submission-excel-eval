"""Audit comparator.

Given an extracted input workbook (potentially many records per location across
many sheets) and an extracted output (one record per location), produce an
audit report covering:

  * Location-count parity (input distinct locations vs. output rows)
  * Locations in input missing from output (and vice versa)
  * Field-level discrepancies per location (input value vs. output value),
    using fuzzy matching on identity (name + address + building type) so
    cosmetic differences don't cause false negatives.
  * Locations in output with fields that are not present anywhere in the
    input for that location (possible fabrications / mis-joins).
  * Coverage summary: which input fields never made it into the output.

The matcher uses rapidfuzz token_set_ratio on a composite identity string.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from rapidfuzz import fuzz

from .extractor import (
    ExtractedWorkbook,
    Record,
    _norm_header,
    _norm_value,
    group_records_by_location,
)

MATCH_THRESHOLD = 85  # token_set_ratio score for matching input <-> output


def _identity_string(rec_or_fields: Any) -> str:
    if isinstance(rec_or_fields, Record):
        f = rec_or_fields.fields
    else:
        f = rec_or_fields
    parts = [
        f.get("location name") or f.get("structure name") or "",
        f.get("street address") or f.get("address") or "",
        f.get("city") or "",
        f.get("building type") or "",
    ]
    return " | ".join(_norm_value(p) for p in parts if p)


def _consolidate_input_location(records: list[Record]) -> dict[str, Any]:
    """Merge multiple input records (across sheets) for one location.

    For each normalized field, keeps the first non-null value but records
    *all* observed values so we can detect intra-input contradictions.
    """
    merged: dict[str, Any] = {}
    conflicts: dict[str, list[tuple[str, Any]]] = {}
    provenance: dict[str, list[tuple[str, str]]] = {}
    for rec in records:
        for k, v in rec.fields.items():
            if v in (None, ""):
                continue
            provenance.setdefault(k, []).append((rec.source_sheet, rec.source_anchor))
            if k not in merged:
                merged[k] = v
            elif _norm_value(merged[k]) != _norm_value(v):
                conflicts.setdefault(k, [(rec.source_sheet, merged[k])]).append(
                    (rec.source_sheet, v)
                )
    return {"fields": merged, "conflicts": conflicts, "provenance": provenance}


def _values_equal(a: Any, b: Any) -> bool:
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    # numeric tolerance
    try:
        fa, fb = float(a), float(b)
        return abs(fa - fb) < 1e-6 or (fb != 0 and abs(fa - fb) / abs(fb) < 1e-4)
    except (TypeError, ValueError):
        pass
    return _norm_value(a) == _norm_value(b)


@dataclass
class LocationAudit:
    key: str
    identity: str
    matched: bool = False
    output_identity: str | None = None
    match_score: float | None = None
    field_diffs: list[dict[str, Any]] = field(default_factory=list)
    missing_in_output: list[str] = field(default_factory=list)
    extra_in_output: list[str] = field(default_factory=list)
    input_conflicts: dict[str, list] = field(default_factory=dict)
    # Full consolidated values for side-by-side rendering (not serialised to JSON
    # by render_json's default dataclass walker -- these are dicts of native
    # python values so they round-trip fine).
    input_fields: dict[str, Any] = field(default_factory=dict)
    output_fields: dict[str, Any] = field(default_factory=dict)
    input_provenance: dict[str, list] = field(default_factory=dict)


@dataclass
class AuditReport:
    input_location_count: int = 0
    output_location_count: int = 0
    matched_count: int = 0
    unmatched_input: list[str] = field(default_factory=list)
    unmatched_output: list[str] = field(default_factory=list)
    locations: list[LocationAudit] = field(default_factory=list)
    sheet_record_counts: dict[str, int] = field(default_factory=dict)
    input_fields_never_in_output: list[str] = field(default_factory=list)
    output_fields_never_in_input: list[str] = field(default_factory=list)


def compare(input_wb: ExtractedWorkbook, output_records: list[Record]) -> AuditReport:
    report = AuditReport(sheet_record_counts=dict(input_wb.sheet_record_counts))

    # Group input by location identity
    grouped = group_records_by_location(input_wb.records)
    consolidated: dict[str, dict[str, Any]] = {
        k: _consolidate_input_location(v) for k, v in grouped.items()
    }
    report.input_location_count = len(consolidated)

    # Build output index
    output_by_key: dict[str, Record] = {}
    for rec in output_records:
        name = rec.get("location name")
        if not name:
            continue
        output_by_key[_norm_value(name)] = rec
    report.output_location_count = len(output_by_key)

    used_output_keys: set[str] = set()
    all_input_fields: set[str] = set()
    all_output_fields: set[str] = set()

    for key, data in sorted(consolidated.items()):
        in_fields = data["fields"]
        all_input_fields.update(in_fields.keys())
        identity = _identity_string(in_fields)
        audit = LocationAudit(
            key=key,
            identity=identity,
            input_conflicts={k: v for k, v in data["conflicts"].items()},
            input_fields=dict(in_fields),
            input_provenance={k: list(v) for k, v in data["provenance"].items()},
        )

        # Try direct key match
        out_rec = output_by_key.get(key)
        score = 100.0 if out_rec else 0.0

        # Fuzzy fallback
        if out_rec is None:
            best_key, best_score = None, 0.0
            for ok, orec in output_by_key.items():
                if ok in used_output_keys:
                    continue
                s = fuzz.token_set_ratio(identity, _identity_string(orec))
                if s > best_score:
                    best_key, best_score = ok, s
            if best_key and best_score >= MATCH_THRESHOLD:
                out_rec = output_by_key[best_key]
                score = best_score
                key_for_used = best_key
            else:
                report.unmatched_input.append(identity or key)
                report.locations.append(audit)
                continue
        else:
            key_for_used = key

        used_output_keys.add(key_for_used)
        audit.matched = True
        audit.output_identity = _identity_string(out_rec)
        audit.match_score = score
        audit.output_fields = dict(out_rec.fields)
        report.matched_count += 1

        out_fields = out_rec.fields
        all_output_fields.update(out_fields.keys())

        # Compare every input field with output
        for fld, in_val in in_fields.items():
            if fld not in out_fields:
                audit.missing_in_output.append(fld)
                continue
            out_val = out_fields.get(fld)
            if not _values_equal(in_val, out_val):
                audit.field_diffs.append(
                    {
                        "field": fld,
                        "input_value": in_val,
                        "output_value": out_val,
                        "input_sources": data["provenance"].get(fld, []),
                    }
                )

        # Fields in output but never in input for this location
        for fld, out_val in out_fields.items():
            if fld in in_fields:
                continue
            if out_val in (None, ""):
                continue
            audit.extra_in_output.append(fld)

        report.locations.append(audit)

    # Unmatched output rows
    for ok, orec in output_by_key.items():
        if ok not in used_output_keys:
            report.unmatched_output.append(_identity_string(orec))
            all_output_fields.update(orec.fields.keys())

    report.input_fields_never_in_output = sorted(all_input_fields - all_output_fields)
    report.output_fields_never_in_input = sorted(all_output_fields - all_input_fields)

    return report


def render_markdown(report: AuditReport) -> str:
    lines: list[str] = []
    lines.append("# Submission Excel Audit Report\n")
    lines.append("## Counts\n")
    lines.append(f"- Input distinct locations: **{report.input_location_count}**")
    lines.append(f"- Output rows: **{report.output_location_count}**")
    lines.append(f"- Matched: **{report.matched_count}**")
    lines.append(f"- Unmatched input: **{len(report.unmatched_input)}**")
    lines.append(f"- Unmatched output: **{len(report.unmatched_output)}**\n")

    lines.append("## Records extracted per input sheet\n")
    for sheet, n in report.sheet_record_counts.items():
        lines.append(f"- `{sheet}`: {n}")
    lines.append("")

    if report.unmatched_input:
        lines.append("## Locations in input but missing from output\n")
        for s in report.unmatched_input:
            lines.append(f"- {s}")
        lines.append("")
    if report.unmatched_output:
        lines.append("## Rows in output not found in input\n")
        for s in report.unmatched_output:
            lines.append(f"- {s}")
        lines.append("")

    lines.append("## Field coverage\n")
    if report.input_fields_never_in_output:
        lines.append("**Input fields never appearing in output:**")
        for f in report.input_fields_never_in_output:
            lines.append(f"- `{f}`")
        lines.append("")
    if report.output_fields_never_in_input:
        lines.append("**Output fields never appearing in input:**")
        for f in report.output_fields_never_in_input:
            lines.append(f"- `{f}`")
        lines.append("")

    lines.append("## Per-location audit\n")
    for a in report.locations:
        if not (
            a.field_diffs
            or a.missing_in_output
            or a.extra_in_output
            or a.input_conflicts
        ):
            continue
        lines.append(f"### {a.identity or a.key}")
        if a.match_score is not None and a.match_score < 100:
            lines.append(
                f"*Matched via fuzzy score {a.match_score:.0f} → "
                f"`{a.output_identity}`*"
            )
        if a.input_conflicts:
            lines.append("\n**Conflicting values within input sheets:**")
            for fld, vals in a.input_conflicts.items():
                vstr = "; ".join(f"{s}={v!r}" for s, v in vals)
                lines.append(f"- `{fld}`: {vstr}")
        if a.field_diffs:
            lines.append("\n**Field discrepancies (input → output):**")
            lines.append("| Field | Input | Output | Input source(s) |")
            lines.append("|---|---|---|---|")
            for d in a.field_diffs:
                srcs = ", ".join(f"{s}!{a_}" for s, a_ in d["input_sources"])
                lines.append(
                    f"| `{d['field']}` | {d['input_value']!r} | "
                    f"{d['output_value']!r} | {srcs} |"
                )
        if a.missing_in_output:
            lines.append(
                "\n**Present in input but missing from output:** "
                + ", ".join(f"`{f}`" for f in a.missing_in_output)
            )
        if a.extra_in_output:
            lines.append(
                "\n**Present in output but not in input:** "
                + ", ".join(f"`{f}`" for f in a.extra_in_output)
            )
        lines.append("")

    return "\n".join(lines)


def render_json(report: AuditReport) -> str:
    # Fields kept on LocationAudit purely for the Excel renderer -- omit from
    # the JSON output to keep the schema stable and lean.
    _SKIP = {"input_fields", "output_fields", "input_provenance"}

    def to_dict(o: Any) -> Any:
        if hasattr(o, "__dataclass_fields__"):
            return {
                k: to_dict(getattr(o, k))
                for k in o.__dataclass_fields__
                if k not in _SKIP
            }
        if isinstance(o, dict):
            return {k: to_dict(v) for k, v in o.items()}
        if isinstance(o, (list, tuple)):
            return [to_dict(x) for x in o]
        return o

    return json.dumps(to_dict(report), indent=2, default=str)


def render_xlsx(report: AuditReport, path: str) -> None:
    """Write a multi-sheet Excel workbook for visual side-by-side comparison.

    Sheets:
      - Summary: counts + sheet record counts + global field coverage.
      - Locations: one row per location with match status and issue counts.
      - Field Comparison: one row per (location, field) showing input value vs.
        output value, colour-coded (red = mismatch, yellow = missing in output,
        gray = present only in output, white = equal).
      - Unmatched: any unmatched input or output identities.
    """
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()

    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="305496")
    fill_mismatch = PatternFill("solid", fgColor="F8CBAD")  # red-ish
    fill_missing = PatternFill("solid", fgColor="FFE699")  # yellow
    fill_extra = PatternFill("solid", fgColor="D9D9D9")  # gray
    fill_equal = PatternFill("solid", fgColor="E2EFDA")  # green
    wrap = Alignment(wrap_text=True, vertical="top")

    def write_header(ws, headers: list[str]) -> None:
        for i, h in enumerate(headers, 1):
            c = ws.cell(row=1, column=i, value=h)
            c.font = header_font
            c.fill = header_fill
        ws.freeze_panes = "A2"

    def autosize(ws, max_widths: dict[int, int] | None = None) -> None:
        for col_cells in ws.columns:
            col = col_cells[0].column
            longest = 0
            for cell in col_cells:
                v = "" if cell.value is None else str(cell.value)
                # only consider first line for sizing
                longest = max(longest, len(v.splitlines()[0]) if v else 0)
            width = min(longest + 2, (max_widths or {}).get(col, 60))
            ws.column_dimensions[get_column_letter(col)].width = max(width, 10)

    # ---- Summary ----
    ws = wb.active
    ws.title = "Summary"
    rows = [
        ("Metric", "Value"),
        ("Input distinct locations", report.input_location_count),
        ("Output rows", report.output_location_count),
        ("Matched", report.matched_count),
        ("Unmatched input", len(report.unmatched_input)),
        ("Unmatched output", len(report.unmatched_output)),
        ("", ""),
        ("Input sheet", "Records extracted"),
    ]
    for sheet, n in report.sheet_record_counts.items():
        rows.append((sheet, n))
    rows.append(("", ""))
    rows.append(("Input fields never appearing in output", ""))
    for f in report.input_fields_never_in_output:
        rows.append(("", f))
    rows.append(("", ""))
    rows.append(("Output fields never appearing in input", ""))
    for f in report.output_fields_never_in_input:
        rows.append(("", f))
    for i, (a, b) in enumerate(rows, 1):
        ca = ws.cell(row=i, column=1, value=a)
        cb = ws.cell(row=i, column=2, value=b)
        if i == 1 or (
            isinstance(a, str)
            and a
            in {
                "Input sheet",
                "Input fields never appearing in output",
                "Output fields never appearing in input",
                "Metric",
            }
        ):
            ca.font = header_font
            cb.font = header_font
            ca.fill = header_fill
            cb.fill = header_fill
    ws.column_dimensions["A"].width = 45
    ws.column_dimensions["B"].width = 40

    # ---- Locations ----
    ws = wb.create_sheet("Locations")
    headers = [
        "Key",
        "Identity",
        "Matched",
        "Match score",
        "Output identity",
        "# field diffs",
        "# missing in output",
        "# extra in output",
        "# input conflicts",
    ]
    write_header(ws, headers)
    for i, a in enumerate(report.locations, 2):
        ws.cell(row=i, column=1, value=a.key)
        ws.cell(row=i, column=2, value=a.identity)
        ws.cell(row=i, column=3, value="yes" if a.matched else "NO")
        ws.cell(
            row=i,
            column=4,
            value=round(a.match_score, 1) if a.match_score is not None else None,
        )
        ws.cell(row=i, column=5, value=a.output_identity)
        ws.cell(row=i, column=6, value=len(a.field_diffs))
        ws.cell(row=i, column=7, value=len(a.missing_in_output))
        ws.cell(row=i, column=8, value=len(a.extra_in_output))
        ws.cell(row=i, column=9, value=len(a.input_conflicts))
        if not a.matched:
            for col in range(1, len(headers) + 1):
                ws.cell(row=i, column=col).fill = fill_mismatch
        elif a.field_diffs or a.extra_in_output:
            ws.cell(row=i, column=6).fill = (
                fill_mismatch if a.field_diffs else fill_equal
            )
            ws.cell(row=i, column=8).fill = (
                fill_extra if a.extra_in_output else fill_equal
            )
        if a.missing_in_output:
            ws.cell(row=i, column=7).fill = fill_missing
    autosize(ws, {2: 60, 5: 60})

    # ---- Field Comparison ----
    ws = wb.create_sheet("Field Comparison")
    headers = [
        "Location",
        "Field",
        "Input value",
        "Output value",
        "Status",
        "Input source(s)",
    ]
    write_header(ws, headers)
    row_idx = 2
    diff_index: dict[tuple[str, str], dict[str, Any]] = {}
    for a in report.locations:
        for d in a.field_diffs:
            diff_index[(a.key, d["field"])] = d

    for a in report.locations:
        fields = sorted(set(a.input_fields) | set(a.output_fields))
        for fld in fields:
            in_v = a.input_fields.get(fld)
            out_v = a.output_fields.get(fld)
            in_present = fld in a.input_fields and in_v not in (None, "")
            out_present = fld in a.output_fields and out_v not in (None, "")
            if in_present and out_present:
                if (a.key, fld) in diff_index:
                    status = "MISMATCH"
                    fill = fill_mismatch
                else:
                    status = "equal"
                    fill = fill_equal
            elif in_present and not out_present:
                status = "missing in output"
                fill = fill_missing
            elif out_present and not in_present:
                status = "extra in output"
                fill = fill_extra
            else:
                continue
            srcs = a.input_provenance.get(fld, [])
            srcs_str = ", ".join(f"{s}!{anchor}" for s, anchor in srcs)
            ws.cell(row=row_idx, column=1, value=a.identity or a.key)
            ws.cell(row=row_idx, column=2, value=fld)
            ws.cell(row=row_idx, column=3, value=_to_cell(in_v))
            ws.cell(row=row_idx, column=4, value=_to_cell(out_v))
            ws.cell(row=row_idx, column=5, value=status)
            ws.cell(row=row_idx, column=6, value=srcs_str)
            for col in range(1, len(headers) + 1):
                c = ws.cell(row=row_idx, column=col)
                c.fill = fill
                c.alignment = wrap
            row_idx += 1
    ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{row_idx - 1}"
    autosize(ws, {1: 50, 3: 40, 4: 40, 6: 40})

    # ---- Unmatched ----
    ws = wb.create_sheet("Unmatched")
    ws.cell(row=1, column=1, value="Side").font = header_font
    ws.cell(row=1, column=2, value="Identity").font = header_font
    ws.cell(row=1, column=1).fill = header_fill
    ws.cell(row=1, column=2).fill = header_fill
    r = 2
    for s in report.unmatched_input:
        ws.cell(row=r, column=1, value="input only")
        ws.cell(row=r, column=2, value=s)
        for col in (1, 2):
            ws.cell(row=r, column=col).fill = fill_missing
        r += 1
    for s in report.unmatched_output:
        ws.cell(row=r, column=1, value="output only")
        ws.cell(row=r, column=2, value=s)
        for col in (1, 2):
            ws.cell(row=r, column=col).fill = fill_extra
        r += 1
    ws.column_dimensions["A"].width = 15
    ws.column_dimensions["B"].width = 80

    wb.save(path)


def _to_cell(v: Any) -> Any:
    """Coerce a value into something Excel will accept."""
    if v is None:
        return None
    if isinstance(v, (int, float, str, bool)):
        return v
    return str(v)
