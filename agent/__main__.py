"""CLI entry point — python -m agent."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m agent",
        description="Submission Evaluation Agent — validate extraction pipeline output",
    )
    parser.add_argument(
        "input_docs",
        nargs="*",
        help="Source documents (Excel/PDF). Defaults to input/ directory.",
    )
    parser.add_argument(
        "--pipeline-output",
        type=Path,
        default=Path("output"),
        help="Pipeline output directory (default: output/)",
    )
    parser.add_argument(
        "--report-dir",
        type=Path,
        default=Path("reports"),
        help="Report output directory (default: reports/)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would be processed without calling APIs",
    )
    parser.add_argument(
        "--interactive",
        action="store_true",
        help="Enter interactive mode after evaluation",
    )
    return parser


def _discover_inputs(paths: list[str]) -> list[str]:
    """Resolve input paths, defaulting to input/ directory."""
    if paths:
        resolved = []
        for p in paths:
            path = Path(p)
            if not path.exists():
                print(f"Error: file not found: {p}", file=sys.stderr)
                sys.exit(2)
            resolved.append(str(path.resolve()))
        return resolved

    input_dir = Path("input")
    if not input_dir.exists():
        print(
            "Error: no input files specified and input/ directory not found",
            file=sys.stderr,
        )
        sys.exit(2)

    files = sorted(
        str(p.resolve())
        for p in input_dir.iterdir()
        if p.suffix.lower() in (".xlsx", ".pdf", ".xls")
    )
    if not files:
        print("Error: no .xlsx or .pdf files found in input/", file=sys.stderr)
        sys.exit(2)
    return files


def _dry_run(inputs: list[str], output_dir: Path, report_dir: Path) -> None:
    """Print detailed execution plan without calling APIs."""
    from datetime import datetime
    from agent.config import load_config

    print("=" * 60)
    print("DRY RUN — Evaluation Plan")
    print("=" * 60)

    # Input documents with extraction methods
    print(f"\nInput documents ({len(inputs)}):")
    for f in inputs:
        ext = Path(f).suffix.lower()
        if ext in (".xlsx", ".xls"):
            method = "Content Understanding + Deterministic"
        elif ext == ".pdf":
            method = "Content Understanding only"
        else:
            method = "Unknown"
        print(f"  - {Path(f).name} ({method})")

    # Pipeline output
    print(f"\nPipeline output: {output_dir}")

    # Tools to invoke
    tools = [
        "extract_deterministic",
        "extract_with_cu",
        "reconcile",
        "run_audit",
        "compute_field_confidence",
    ]
    print("\nTools to invoke:")
    for t in tools:
        print(f"  - {t}")

    # Model config
    try:
        config = load_config()
        model = config.azure_openai_model
    except Exception:
        model = "gpt-4o (default, config not loaded)"
    print(f"\nModel: {model}")

    # Report directory
    timestamp = datetime.now().strftime("%Y%m%dT%H%M%S")
    print(f"Report dir: {report_dir / f'agent-run-{timestamp}'}")

    print(f"\n{'=' * 60}")
    print("No API calls will be made.")


def _print_summary(result) -> None:
    """Print evaluation summary to stdout."""
    print(f"\n{'='*60}")
    print(f"EVALUATION COMPLETE — Run {result.run_id}")
    print(f"{'='*60}")
    print(f"Timestamp:   {result.timestamp}")
    print(f"Confidence:  {result.overall_confidence:.1%}")
    print(f"Locations:   {len(result.locations)}")

    if result.warnings:
        print(f"\nWarnings ({len(result.warnings)}):")
        for w in result.warnings:
            print(f"  \u26a0 {w}")

    # Verdict summary
    from agent.models.evaluation import Verdict

    counts = {v: 0 for v in Verdict}
    for loc in result.locations:
        for fe in loc.field_evaluations:
            counts[fe.verdict] += 1

    print("\nField Verdicts:")
    for v, c in counts.items():
        if c > 0:
            print(f"  {v.value:12s}: {c}")

    # Low confidence locations
    low_conf = [loc for loc in result.locations if loc.confidence < 0.7]
    if low_conf:
        print(f"\nLow Confidence Locations ({len(low_conf)}):")
        for loc in low_conf[:10]:
            print(f"  {loc.location_key} \u2014 {loc.confidence:.1%}")


def _write_reports(result, report_dir: Path) -> None:
    """Write evaluation reports to disk via reports module."""
    from agent.reports import write_reports

    output_dir = write_reports(result, report_dir)
    print(f"\nReports written to: {output_dir}")


def main() -> int:
    """Main CLI entry point."""
    from agent.logging_config import configure_logging

    configure_logging(level="INFO")

    parser = _build_parser()
    args = parser.parse_args()

    inputs = _discover_inputs(args.input_docs)

    if args.dry_run:
        _dry_run(inputs, args.pipeline_output, args.report_dir)
        return 0

    try:
        from agent import evaluate

        result = evaluate(
            input_paths=inputs,
            pipeline_output_path=args.pipeline_output,
            report_dir=None,  # We handle reporting ourselves
        )
    except RuntimeError as e:
        print(f"Configuration error: {e}", file=sys.stderr)
        return 2
    except FileNotFoundError as e:
        print(f"File error: {e}", file=sys.stderr)
        return 2
    except Exception as e:
        print(f"Evaluation failed: {e}", file=sys.stderr)
        return 2

    _print_summary(result)
    _write_reports(result, args.report_dir)

    if args.interactive:
        from agent.interactive import run_interactive

        run_interactive(result)
        return 0

    # Exit code based on findings
    from agent.models.evaluation import Verdict

    has_issues = any(
        fe.verdict in (Verdict.MISMATCH, Verdict.FABRICATED)
        for loc in result.locations
        for fe in loc.field_evaluations
    )
    return 1 if has_issues else 0


if __name__ == "__main__":
    sys.exit(main())
