"""CLI entry point.

Usage:
    python -m src.evaluate [input.xlsx] [output.xlsx] [--json out.json] [--md out.md]

Defaults:
    input.xlsx  -> the single .xlsx file in ./input/
    output.xlsx -> the single .xlsx file in ./output/
    reports     -> written to ./reports/audit-report.{md,json}

If neither --json nor --md is given, both default reports are written under
./reports/.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .auditor import compare, render_json, render_markdown, render_xlsx
from .extractor import extract_flat, extract_workbook

REPO_ROOT = Path(__file__).resolve().parent.parent
INPUT_DIR = REPO_ROOT / "input"
OUTPUT_DIR = REPO_ROOT / "output"
REPORTS_DIR = REPO_ROOT / "reports"


def _resolve_xlsx(explicit: str | None, directory: Path, label: str) -> Path:
    """Return an .xlsx path -- explicit if given, else the lone file in dir."""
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
    args = p.parse_args(argv)

    input_path = _resolve_xlsx(args.input_xlsx, INPUT_DIR, "input")
    output_path = _resolve_xlsx(args.output_xlsx, OUTPUT_DIR, "output")

    in_wb = extract_workbook(str(input_path))
    out_recs = extract_flat(str(output_path))
    report = compare(in_wb, out_recs)

    md_out = Path(args.md_out) if args.md_out else REPORTS_DIR / "audit-report.md"
    json_out = (
        Path(args.json_out) if args.json_out else REPORTS_DIR / "audit-report.json"
    )
    xlsx_out = (
        Path(args.xlsx_out) if args.xlsx_out else REPORTS_DIR / "audit-report.xlsx"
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

    # Exit non-zero when audit finds any problems (useful for CI)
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
