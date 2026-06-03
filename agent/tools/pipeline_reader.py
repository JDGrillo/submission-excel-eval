"""Pipeline output reader tool."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from src.auditor import _identity_string
from src.extractor import Record, extract_flat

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
    return ExtractedRecord(
        fields=record.fields,
        provenance=provenance,
        identity_string=_identity_string(record),
    )


def read_pipeline_output(
    output_dir: str = "output", reports_dir: str = "reports"
) -> dict[str, Any]:
    """Read pipeline's output workbook and audit report.

    Returns:
        {"output_extraction": ExtractionResult dict | None, "audit_report": dict | None}
    """
    try:
        # Resolve paths relative to CWD; reject traversal
        workspace_root = Path.cwd().resolve()
        out_path = (workspace_root / output_dir).resolve()
        rep_path = (workspace_root / reports_dir).resolve()

        if not str(out_path).startswith(str(workspace_root)):
            return {"error": "output_dir path traversal detected"}
        if not str(rep_path).startswith(str(workspace_root)):
            return {"error": "reports_dir path traversal detected"}

        # Find output xlsx (reject ~$ temp files)
        output_extraction = None
        if out_path.is_dir():
            xlsx_files = [
                f
                for f in out_path.iterdir()
                if f.suffix.lower() == ".xlsx" and not f.name.startswith("~$")
            ]
            if xlsx_files:
                # Take most recent by mtime
                xlsx_file = max(xlsx_files, key=lambda f: f.stat().st_mtime)
                records = extract_flat(str(xlsx_file))
                extracted = [_record_to_extracted(r, str(xlsx_file)) for r in records]
                quality = (
                    ExtractionQuality.FULL if extracted else ExtractionQuality.DEGRADED
                )
                result = ExtractionResult(
                    method=ExtractionMethod.DETERMINISTIC,
                    records=extracted,
                    quality=quality,
                    source_sheets=list({r.source_sheet for r in records}),
                    warnings=[],
                )
                output_extraction = result.model_dump()

        # Find audit report JSON
        audit_report = None
        report_file = rep_path / "audit-report.json"
        if report_file.is_file():
            audit_report = json.loads(report_file.read_text(encoding="utf-8"))

        return {
            "output_extraction": output_extraction,
            "audit_report": audit_report,
        }

    except Exception as e:
        return {"error": str(e), "details": type(e).__name__}


TOOL_SCHEMA = {
    "name": "read_pipeline_output",
    "description": (
        "Read the existing deterministic pipeline's output workbook and audit "
        "report for cross-validation."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "output_dir": {
                "type": "string",
                "description": "Directory containing output .xlsx",
                "default": "output",
            },
            "reports_dir": {
                "type": "string",
                "description": "Directory containing audit-report.json",
                "default": "reports",
            },
        },
    },
}
