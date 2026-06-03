"""Report generation — JSON + Markdown evaluation reports."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from agent.models.evaluation import EvaluationRun, Verdict


def write_reports(result: EvaluationRun, report_dir: str | Path = "reports") -> Path:
    """Write JSON and Markdown reports to a timestamped run folder.

    Args:
        result: Complete evaluation result
        report_dir: Base reports directory

    Returns:
        Path to the created run folder
    """
    report_dir = Path(report_dir)
    timestamp = datetime.now().strftime("%Y%m%dT%H%M%S")
    run_dir = report_dir / f"agent-run-{timestamp}"
    run_dir.mkdir(parents=True, exist_ok=True)

    _write_json_report(result, run_dir)
    _write_markdown_report(result, run_dir)

    return run_dir


def _write_json_report(result: EvaluationRun, run_dir: Path) -> None:
    """Write full machine-readable JSON report."""
    data = result.model_dump(mode="json")
    path = run_dir / "evaluation.json"
    path.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")


def _write_markdown_report(result: EvaluationRun, run_dir: Path) -> None:
    """Write human-readable Markdown report."""
    lines: list[str] = []

    # Header
    lines.append("# Evaluation Report")
    lines.append("")
    lines.append(f"**Run ID**: {result.run_id}")
    lines.append(f"**Timestamp**: {result.timestamp}")
    lines.append(f"**Overall Confidence**: {result.overall_confidence:.1%}")
    lines.append(f"**Locations Evaluated**: {len(result.locations)}")
    lines.append("")

    # Input files
    if result.input_paths:
        lines.append("## Input Documents")
        for p in result.input_paths:
            lines.append(f"- `{p}`")
        lines.append("")

    # Warnings
    if result.warnings:
        lines.append("## Warnings")
        for w in result.warnings:
            lines.append(f"- ⚠️ {w}")
        lines.append("")

    # Summary table
    lines.append("## Location Summary")
    lines.append("")
    lines.append(
        "| Location | Confidence | Fields | Matches | Mismatches | Ambiguous | Fabricated |"
    )
    lines.append(
        "|----------|-----------|--------|---------|------------|-----------|------------|"
    )

    for loc in result.locations:
        counts = {v: 0 for v in Verdict}
        for fe in loc.field_evaluations:
            counts[fe.verdict] += 1
        lines.append(
            f"| {loc.location_key} | {loc.confidence:.1%} | "
            f"{len(loc.field_evaluations)} | {counts[Verdict.MATCH]} | "
            f"{counts[Verdict.MISMATCH]} | {counts[Verdict.AMBIGUOUS]} | "
            f"{counts[Verdict.FABRICATED]} |"
        )
    lines.append("")

    # Flagged issues
    issues = [
        (loc, fe)
        for loc in result.locations
        for fe in loc.field_evaluations
        if fe.verdict != Verdict.MATCH
    ]
    if issues:
        lines.append("## Flagged Issues")
        lines.append("")
        for loc, fe in issues:
            icon = {"mismatch": "❌", "ambiguous": "❓", "fabricated": "🚨"}.get(
                fe.verdict.value, "⚠️"
            )
            lines.append(f"### {icon} [{loc.location_key}] {fe.field_name}")
            lines.append(f"- **Verdict**: {fe.verdict.value}")
            lines.append(f"- **Confidence**: {fe.confidence:.1%}")
            lines.append(f"- **Agent Value**: `{fe.agent_value}`")
            lines.append(f"- **Pipeline Value**: `{fe.pipeline_value}`")
            if fe.explanation:
                lines.append(f"- **Explanation**: {fe.explanation}")
            lines.append("")

    # Fabrication alerts (dedicated section)
    fabrications = [(loc, fe) for loc, fe in issues if fe.verdict == Verdict.FABRICATED]
    if fabrications:
        lines.append("## 🚨 Fabrication Alerts")
        lines.append("")
        lines.append(
            "These fields appear in pipeline output but cannot be traced to any source document:"
        )
        lines.append("")
        for loc, fe in fabrications:
            lines.append(
                f"- **[{loc.location_key}] {fe.field_name}**: pipeline=`{fe.pipeline_value}` — {fe.explanation}"
            )
        lines.append("")

    # Recommendations
    lines.append("## Recommendations")
    lines.append("")
    if fabrications:
        lines.append(
            "- 🚨 Investigate fabricated fields — data not supported by source documents"
        )
    mismatches = [x for x in issues if x[1].verdict == Verdict.MISMATCH]
    if mismatches:
        lines.append(
            f"- ❌ Review {len(mismatches)} mismatch(es) — pipeline output differs from source"
        )
    ambiguous = [x for x in issues if x[1].verdict == Verdict.AMBIGUOUS]
    if ambiguous:
        lines.append(f"- ❓ {len(ambiguous)} ambiguous field(s) need manual review")
    if not issues:
        lines.append("- ✅ All fields match — pipeline output appears correct")
    lines.append("")

    # Footer
    lines.append("---")
    lines.append(f"*Generated by Submission Evaluation Agent — {result.timestamp}*")

    path = run_dir / "evaluation.md"
    path.write_text("\n".join(lines), encoding="utf-8")
