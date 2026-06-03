"""Deterministic extraction tool wrapping src/extractor.py logic."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from src.extractor import (
    Record,
    extract_flat,
    extract_workbook,
)
from src.auditor import _identity_string

from agent.models.extraction import (
    ExtractionMethod,
    ExtractionQuality,
    ExtractionResult,
    ExtractedRecord,
    Provenance,
)


def _record_to_extracted(record: Record, source_file: str) -> ExtractedRecord:
    """Convert src.extractor.Record -> agent ExtractedRecord."""
    provenance = Provenance(
        source_file=source_file,
        sheet_name=record.source_sheet,
        cell_ref=record.source_anchor,
    )
    identity = _identity_string(record)
    return ExtractedRecord(
        fields=record.fields,
        provenance=provenance,
        identity_string=identity,
    )


def extract_deterministic(file_path: str, mode: str = "workbook") -> dict[str, Any]:
    """Agent function tool: deterministic extraction.

    Args:
        file_path: Path to Excel file
        mode: "workbook" (multi-sheet input) or "flat" (single-sheet output)

    Returns:
        ExtractionResult serialized as dict
    """
    try:
        p = Path(file_path)
        if not p.exists():
            return {"error": f"File not found: {file_path}"}
        if not p.suffix.lower() in (".xlsx", ".xls"):
            return {"error": f"Unsupported file type: {p.suffix}"}

        if mode == "workbook":
            wb = extract_workbook(str(p))
            records = wb.records
            source_sheets = list(wb.sheet_record_counts.keys())
            warnings = [
                f"Skipped row in {sheet} row {row}: {reason}"
                for sheet, row, reason in wb.skipped_rows
            ]
        elif mode == "flat":
            records = extract_flat(str(p))
            source_sheets = list({r.source_sheet for r in records})
            warnings = []
        else:
            return {"error": f"Invalid mode: {mode}. Use 'workbook' or 'flat'."}

        extracted_records = [_record_to_extracted(r, str(p)) for r in records]

        quality = ExtractionQuality.FULL
        if not extracted_records:
            quality = ExtractionQuality.DEGRADED
        elif len(warnings) > 5:
            quality = ExtractionQuality.PARTIAL

        result = ExtractionResult(
            method=ExtractionMethod.DETERMINISTIC,
            records=extracted_records,
            quality=quality,
            source_sheets=source_sheets,
            warnings=warnings,
        )
        return result.model_dump()

    except Exception as e:
        return {"error": str(e), "details": type(e).__name__}


TOOL_SCHEMA = {
    "name": "extract_deterministic",
    "description": (
        "Extract structured data from an Excel file using deterministic heuristics "
        "(src/extractor.py). Handles multi-sheet SOVs with side-by-side blocks, "
        "stacked tables, header normalization."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "file_path": {
                "type": "string",
                "description": "Path to the Excel (.xlsx) file",
            },
            "mode": {
                "type": "string",
                "enum": ["workbook", "flat"],
                "description": "workbook for multi-sheet input SOVs, flat for single-sheet output",
            },
        },
        "required": ["file_path"],
    },
}
