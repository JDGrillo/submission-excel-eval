"""Auditor tool for field comparison."""

from __future__ import annotations

import json
from typing import Any

from src.auditor import compare, render_json
from src.extractor import ExtractedWorkbook, Record


def _extracted_record_to_src(rec_dict: dict[str, Any]) -> Record:
    """Convert an ExtractedRecord dict back to a src.extractor.Record."""
    fields = rec_dict.get("fields", {})
    prov = rec_dict.get("provenance", {})
    return Record(
        fields=fields,
        source_sheet=prov.get("sheet_name", ""),
        source_anchor=prov.get("cell_ref", ""),
    )


def _extraction_result_to_src_records(extraction: dict[str, Any]) -> list[Record]:
    """Convert ExtractionResult dict -> list of src.extractor.Record."""
    records_data = extraction.get("records", [])
    return [_extracted_record_to_src(r) for r in records_data]


def _extraction_result_to_workbook(extraction: dict[str, Any]) -> ExtractedWorkbook:
    """Convert ExtractionResult dict -> ExtractedWorkbook for auditor compare()."""
    records = _extraction_result_to_src_records(extraction)
    sheet_counts: dict[str, int] = {}
    for r in records:
        sheet_counts[r.source_sheet] = sheet_counts.get(r.source_sheet, 0) + 1
    return ExtractedWorkbook(
        records=records,
        sheet_record_counts=sheet_counts,
        skipped_rows=[],
    )


def run_audit(
    input_extraction: dict[str, Any], output_extraction: dict[str, Any]
) -> dict[str, Any]:
    """Agent function tool: compare agent's extraction against pipeline output.

    Args:
        input_extraction: ExtractionResult dict (agent's merged extraction from source docs)
        output_extraction: ExtractionResult dict (pipeline's flat output)

    Returns:
        {"report": serialized AuditReport, "summary": {counts, match_rate, issues}}
    """
    try:
        input_wb = _extraction_result_to_workbook(input_extraction)
        output_records = _extraction_result_to_src_records(output_extraction)

        report = compare(input_wb, output_records)
        report_json = render_json(report)

        # Build summary
        total = report.input_location_count
        matched = report.matched_count
        match_rate = (matched / total * 100.0) if total > 0 else 0.0

        summary = {
            "input_location_count": report.input_location_count,
            "output_location_count": report.output_location_count,
            "matched_count": matched,
            "match_rate": round(match_rate, 1),
            "unmatched_input": report.unmatched_input,
            "unmatched_output": report.unmatched_output,
            "issues_count": len(report.unmatched_input) + len(report.unmatched_output),
        }

        return {
            "report": json.loads(report_json),
            "summary": summary,
        }

    except Exception as e:
        return {"error": str(e), "details": type(e).__name__}


TOOL_SCHEMA = {
    "name": "run_audit",
    "description": (
        "Compare the agent's extraction results against the existing pipeline's "
        "output. Produces per-location field diffs, missing/extra locations, match scores."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "input_extraction": {
                "type": "object",
                "description": "Agent's ExtractionResult (from reconciler)",
            },
            "output_extraction": {
                "type": "object",
                "description": "Pipeline's ExtractionResult (from pipeline_reader)",
            },
        },
        "required": ["input_extraction", "output_extraction"],
    },
}
