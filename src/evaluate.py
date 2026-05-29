"""CLI entry point.

Usage:
    python -m src.evaluate [input.xlsx] [output.xlsx] [--json out.json] [--md out.md]

Defaults: input/output workbooks pulled from ./input/ and ./output/ when
there's exactly one .xlsx in each. Reports written to
./reports/run-<timestamp>/ unless overridden.
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

import openpyxl

from .auditor import compare, render_json, render_markdown, render_xlsx
from .extractor import (
    _norm_header,
    _record_has_location_identity,
    _record_numeric_tiv,
    extract_flat,
    extract_workbook,
    pick_building_source_sheets,
    prime_grounding_from_output_template,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
INPUT_DIR = REPO_ROOT / "input"
OUTPUT_DIR = REPO_ROOT / "output"
REPORTS_DIR = REPO_ROOT / "reports"


def _resolve_xlsx(explicit: str | None, directory: Path, label: str) -> Path:
    """Return an .xlsx path: ``explicit`` if given, else the lone file in dir."""
    if explicit:
        return Path(explicit)
    if not directory.is_dir():
        raise SystemExit(
            f"{label} directory not found: {directory}. "
            f"Pass the path explicitly or create the directory."
        )
    candidates = sorted(
        p for p in directory.glob("*.xlsx") if not p.name.startswith("~$")
    )
    if not candidates:
        raise SystemExit(f"No .xlsx file found in {directory}.")
    if len(candidates) > 1:
        names = ", ".join(p.name for p in candidates)
        raise SystemExit(
            f"Multiple .xlsx files in {directory} ({names}); "
            f"specify which to use as the {label} workbook."
        )
    return candidates[0]


def write_extracted_input(
    input_wb,
    output_template_path: Path | None,
    out_path: Path,
    source_sheets: list[str] | None = None,
) -> tuple[int, int]:
    """Project extracted input into a tabular workbook (one row per record).

    Column layout: mirrors ``output_template_path``'s header row when given;
    otherwise derived from the union of fields on the selected source
    sheet(s) in first-seen order.

    Emits two sheets: ``Extracted Input`` (rows with a numeric TIV) and
    ``No TIV`` (sub-building rows rolled up into a parent in the output).

    Returns ``(rows_with_tiv, rows_without_tiv)``.
    """
    if source_sheets is None:
        source_sheets = pick_building_source_sheets(input_wb.records)
    src_set = set(source_sheets)

    rows = [
        r
        for r in input_wb.records
        if r.source_sheet in src_set and _record_has_location_identity(r)
    ]

    if output_template_path is not None:
        tmpl = openpyxl.load_workbook(
            str(output_template_path), read_only=True, data_only=True
        )
        tmpl_ws = tmpl.worksheets[0]
        header_row = next(tmpl_ws.iter_rows(values_only=True))
        tmpl.close()
        raw_headers = [str(h).strip() if h is not None else "" for h in header_row]
        norm_headers = [_norm_header(h) if h else "" for h in raw_headers]
    else:
        # Derive columns from fields actually present on the selected
        # source sheet(s), preserving first-seen order.
        seen: dict[str, None] = {}
        for r in rows:
            for f in r.fields.keys():
                seen.setdefault(f, None)
        norm_headers = list(seen.keys())
        raw_headers = norm_headers

    def _tiv_of(rec):
        n = _record_numeric_tiv(rec)
        return n if n is not None else 0.0

    with_tiv = [r for r in rows if _tiv_of(r) > 0]
    no_tiv = [r for r in rows if _tiv_of(r) <= 0]

    def _build_row(rec):
        out_row = [rec.fields.get(nh) if nh else None for nh in norm_headers]
        out_row.append(rec.source_sheet)
        out_row.append(rec.source_anchor)
        return out_row

    out_wb = openpyxl.Workbook()
    ws = out_wb.active
    ws.title = "Extracted Input"
    # Emit a second header row showing the normalized key only when the
    # raw template header differs from the field name we look up (i.e.
    # when alias mapping changed something).
    header_a = raw_headers + ["__source_sheet", "__source_anchor"]
    header_b = norm_headers + ["__source_sheet", "__source_anchor"]
    emit_second = raw_headers != norm_headers

    ws.append(header_a)
    if emit_second:
        ws.append(header_b)
    for r in with_tiv:
        ws.append(_build_row(r))

    ws2 = out_wb.create_sheet("No TIV")
    ws2.append(header_a)
    if emit_second:
        ws2.append(header_b)
    for r in no_tiv:
        ws2.append(_build_row(r))

    out_wb.save(str(out_path))
    return len(with_tiv), len(no_tiv)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Audit submission Excel pipeline.")
    p.add_argument(
        "input_xlsx",
        nargs="?",
        help="Messy multi-sheet input workbook (defaults to lone .xlsx in ./input/)",
    )
    p.add_argument(
        "output_xlsx",
        nargs="?",
        help="Flat single-sheet output workbook (defaults to lone .xlsx in ./output/)",
    )
    p.add_argument("--json", dest="json_out", help="Write JSON report here")
    p.add_argument("--md", dest="md_out", help="Write markdown report here")
    p.add_argument(
        "--xlsx",
        dest="xlsx_out",
        help="Write side-by-side Excel comparison workbook here",
    )
    p.add_argument(
        "--extracted-xlsx",
        dest="extracted_out",
        help=(
            "Where to write the extracted-input projection. "
            "Defaults to <run-dir>/extracted-input.xlsx."
        ),
    )
    p.add_argument(
        "--run-dir",
        dest="run_dir",
        help=(
            "Directory for this run's reports. Defaults to "
            "reports/run-<YYYYMMDD-HHMMSS>/."
        ),
    )
    p.add_argument(
        "--extract-only",
        action="store_true",
        help=(
            "Skip the comparison step. Only the per-building extraction "
            "(extracted-input.xlsx) is produced."
        ),
    )
    args = p.parse_args(argv)

    input_path = _resolve_xlsx(args.input_xlsx, INPUT_DIR, "input")

    # Prime extractor grounding from the output workbook's schema so
    # ambiguous input columns can be disambiguated. Available in
    # --extract-only mode too when a lone output workbook is present.
    grounding_path: Path | None = None
    if args.output_xlsx:
        grounding_path = Path(args.output_xlsx)
    elif OUTPUT_DIR.is_dir():
        candidates = sorted(
            p
            for p in OUTPUT_DIR.glob("*.xlsx")
            if not p.name.startswith("~$")
        )
        if len(candidates) == 1:
            grounding_path = candidates[0]
    prime_grounding_from_output_template(
        str(grounding_path) if grounding_path else None
    )

    in_wb = extract_workbook(str(input_path))

    # Timestamped sub-directory under reports/ so historical audits aren't overwritten.
    run_dir = (
        Path(args.run_dir)
        if args.run_dir
        else REPORTS_DIR / f"run-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    )
    run_dir.mkdir(parents=True, exist_ok=True)

    if args.extract_only:
        extracted_out = (
            Path(args.extracted_out)
            if args.extracted_out
            else run_dir / "extracted-input.xlsx"
        )
        extracted_out.parent.mkdir(parents=True, exist_ok=True)
        picked = pick_building_source_sheets(in_wb.records)
        print(
            "Per-sheet record counts: "
            + ", ".join(
                f"{s}={n}" for s, n in in_wb.sheet_record_counts.items()
            )
        )
        print(f"Picked per-building source sheet(s): {picked or '(none)'}")
        n_with, n_without = write_extracted_input(in_wb, None, extracted_out)
        print(
            f"Wrote extracted-input projection "
            f"({n_with} with TIV, {n_without} without): {extracted_out}"
        )
        return 0

    output_path = _resolve_xlsx(args.output_xlsx, OUTPUT_DIR, "output")
    out_recs = extract_flat(str(output_path))
    report = compare(in_wb, out_recs)

    md_out = Path(args.md_out) if args.md_out else run_dir / "audit-report.md"
    json_out = (
        Path(args.json_out) if args.json_out else run_dir / "audit-report.json"
    )
    xlsx_out = (
        Path(args.xlsx_out) if args.xlsx_out else run_dir / "audit-report.xlsx"
    )
    md_out.parent.mkdir(parents=True, exist_ok=True)
    json_out.parent.mkdir(parents=True, exist_ok=True)
    xlsx_out.parent.mkdir(parents=True, exist_ok=True)

    md_out.write_text(render_markdown(report), encoding="utf-8")
    print(f"Wrote markdown report: {md_out}")
    json_out.write_text(render_json(report), encoding="utf-8")
    print(f"Wrote JSON report: {json_out}")
    render_xlsx(report, str(xlsx_out))
    print(f"Wrote Excel report: {xlsx_out}")

    extracted_out = (
        Path(args.extracted_out)
        if args.extracted_out
        else run_dir / "extracted-input.xlsx"
    )
    extracted_out.parent.mkdir(parents=True, exist_ok=True)
    n_with, n_without = write_extracted_input(in_wb, output_path, extracted_out)
    print(
        f"Wrote extracted-input projection "
        f"({n_with} with TIV, {n_without} without): {extracted_out}"
    )

    # Exit non-zero when audit finds any problems (useful for CI).
    has_issues = (
        report.unmatched_input
        or report.unmatched_output
        or any(
            a.field_diffs or a.missing_in_output or a.extra_in_output
            for a in report.locations
        )
    )
    return 1 if has_issues else 0


if __name__ == "__main__":
    sys.exit(main())
