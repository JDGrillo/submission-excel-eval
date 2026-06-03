"""Content Understanding extraction tool using Azure AI Foundry REST API."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import httpx

from agent.config import get_credential, load_config
from agent.models.extraction import (
    ExtractionMethod,
    ExtractionQuality,
    ExtractionResult,
    ExtractedRecord,
    Provenance,
)
from src.extractor import _norm_header

_POLL_INTERVAL = 2.0
_MAX_POLL_SECONDS = 120.0
_API_VERSION = "2024-12-01-preview"


class ContentUnderstandingClient:
    """REST client for Azure AI Foundry Content Understanding."""

    def __init__(self, endpoint: str, credential: Any):
        self.endpoint = endpoint.rstrip("/")
        self.credential = credential
        self._client = httpx.Client(timeout=60.0)

    def _get_token(self) -> str:
        token = self.credential.get_token(
            "https://cognitiveservices.azure.com/.default"
        )
        return token.token

    def _headers(
        self, content_type: str = "application/octet-stream"
    ) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._get_token()}",
            "Content-Type": content_type,
        }

    def analyze(
        self, file_path: str, analyzer_id: str = "prebuilt-layout"
    ) -> dict[str, Any]:
        """Submit document for analysis and poll for results.

        Args:
            file_path: Local path to the document.
            analyzer_id: Analyzer to use.

        Returns:
            Parsed analysis result dict.

        Raises:
            RuntimeError: On timeout, HTTP error, or failed analysis.
        """
        data = Path(file_path).read_bytes()

        url = (
            f"{self.endpoint}/contentunderstanding/analyzers/"
            f"{analyzer_id}:analyze?api-version={_API_VERSION}"
        )

        resp = self._client.post(url, headers=self._headers(), content=data)
        if resp.status_code not in (200, 202):
            raise RuntimeError(
                f"CU analyze request failed: {resp.status_code} {resp.text}"
            )

        # If 202, poll the operation-location header
        if resp.status_code == 202:
            operation_url = resp.headers.get("operation-location")
            if not operation_url:
                raise RuntimeError("No operation-location header in 202 response")
            return self._poll(operation_url)

        return resp.json()

    def _poll(self, operation_url: str) -> dict[str, Any]:
        """Poll operation URL until succeeded or timeout."""
        elapsed = 0.0
        while elapsed < _MAX_POLL_SECONDS:
            time.sleep(_POLL_INTERVAL)
            elapsed += _POLL_INTERVAL

            headers = {
                "Authorization": f"Bearer {self._get_token()}",
            }
            resp = self._client.get(operation_url, headers=headers)
            if resp.status_code != 200:
                raise RuntimeError(f"CU poll failed: {resp.status_code} {resp.text}")

            body = resp.json()
            status = body.get("status", "").lower()
            if status == "succeeded":
                return body.get("result", body)
            if status in ("failed", "canceled"):
                raise RuntimeError(f"CU analysis {status}: {body.get('error', body)}")

        raise RuntimeError(f"CU analysis timed out after {_MAX_POLL_SECONDS}s")


def _normalize_cu_fields(raw_fields: dict[str, Any]) -> dict[str, Any]:
    """Map CU field names to normalized names using src/extractor alias map."""
    return {_norm_header(k): v for k, v in raw_fields.items() if v is not None}


def _parse_records(
    result: dict[str, Any], file_path: str
) -> tuple[list[ExtractedRecord], list[str]]:
    """Parse CU analysis result into ExtractedRecords.

    Returns:
        (records, warnings)
    """
    records: list[ExtractedRecord] = []
    warnings: list[str] = []

    # CU returns documents/pages/tables — adapt to whatever structure is present
    documents = result.get("documents", [])
    if documents:
        for doc in documents:
            fields_raw = doc.get("fields", {})
            # Handle table-style extraction (array of row objects)
            if any(isinstance(v, list) for v in fields_raw.values()):
                # Likely a table with repeated row structure
                rows = _flatten_table_fields(fields_raw)
                for row_fields in rows:
                    norm = _normalize_cu_fields(row_fields)
                    if not norm:
                        continue
                    prov = Provenance(
                        source_file=file_path,
                        page_number=doc.get("pageNumber"),
                    )
                    records.append(
                        ExtractedRecord(
                            fields=norm,
                            provenance=prov,
                            identity_string=_build_identity(norm),
                        )
                    )
            else:
                norm = _normalize_cu_fields(
                    {k: _extract_value(v) for k, v in fields_raw.items()}
                )
                if norm:
                    prov = Provenance(
                        source_file=file_path,
                        page_number=doc.get("pageNumber"),
                    )
                    records.append(
                        ExtractedRecord(
                            fields=norm,
                            provenance=prov,
                            identity_string=_build_identity(norm),
                        )
                    )
    else:
        # Fallback: try tables array
        tables = result.get("tables", [])
        for table in tables:
            table_records = _parse_table(table, file_path)
            records.extend(table_records)
            if not table_records:
                warnings.append("Empty table encountered in CU result")

    return records, warnings


def _extract_value(field_obj: Any) -> Any:
    """Extract value from a CU field object."""
    if isinstance(field_obj, dict):
        return field_obj.get("value", field_obj.get("content"))
    return field_obj


def _flatten_table_fields(fields: dict[str, Any]) -> list[dict[str, Any]]:
    """Convert CU table-style fields {col: [val,...]} to list of row dicts."""
    columns = {k: v for k, v in fields.items() if isinstance(v, list)}
    if not columns:
        return []
    n_rows = max(len(v) for v in columns.values())
    rows: list[dict[str, Any]] = []
    for i in range(n_rows):
        row: dict[str, Any] = {}
        for col, vals in columns.items():
            if i < len(vals):
                row[col] = _extract_value(vals[i])
        rows.append(row)
    return rows


def _parse_table(table: dict[str, Any], file_path: str) -> list[ExtractedRecord]:
    """Parse a CU table structure into records."""
    cells = table.get("cells", [])
    if not cells:
        return []

    # Determine headers from row 0
    headers: dict[int, str] = {}
    data_rows: dict[int, dict[int, Any]] = {}

    for cell in cells:
        row_idx = cell.get("rowIndex", 0)
        col_idx = cell.get("columnIndex", 0)
        content = cell.get("content", "")
        kind = cell.get("kind", "content")

        if kind == "columnHeader" or row_idx == 0:
            headers[col_idx] = content
        else:
            data_rows.setdefault(row_idx, {})[col_idx] = content

    records: list[ExtractedRecord] = []
    for row_idx in sorted(data_rows.keys()):
        row_data = data_rows[row_idx]
        fields: dict[str, Any] = {}
        for col_idx, value in row_data.items():
            header = headers.get(col_idx, f"col_{col_idx}")
            fields[header] = value
        norm = _normalize_cu_fields(fields)
        if norm:
            prov = Provenance(
                source_file=file_path,
                page_number=table.get("pageNumber"),
            )
            records.append(
                ExtractedRecord(
                    fields=norm,
                    provenance=prov,
                    identity_string=_build_identity(norm),
                )
            )
    return records


def _build_identity(fields: dict[str, Any]) -> str:
    """Build identity string from normalized fields."""
    parts = [
        str(fields.get("location name", "") or ""),
        str(fields.get("street address", "") or ""),
        str(fields.get("city", "") or ""),
        str(fields.get("state", "") or ""),
    ]
    return " | ".join(p.strip().lower() for p in parts if p.strip())


def extract_with_cu(file_path: str, doc_type: str = "excel") -> dict[str, Any]:
    """Agent function tool: Content Understanding extraction.

    Args:
        file_path: Path to document (Excel or PDF)
        doc_type: "excel" or "pdf"

    Returns:
        ExtractionResult serialized as dict
    """
    from agent.retry import with_retry, RetryableError

    try:
        p = Path(file_path)
        if not p.exists():
            return {"error": f"File not found: {file_path}"}

        valid_extensions = {
            "excel": (".xlsx", ".xls"),
            "pdf": (".pdf",),
        }
        if doc_type not in valid_extensions:
            return {"error": f"Invalid doc_type: {doc_type}. Use 'excel' or 'pdf'."}

        if p.suffix.lower() not in valid_extensions[doc_type]:
            return {
                "error": f"File extension {p.suffix} does not match doc_type '{doc_type}'"
            }

        config = load_config()
        credential = get_credential()
        client = ContentUnderstandingClient(
            endpoint=config.azure_content_understanding_endpoint,
            credential=credential,
        )

        @with_retry(
            max_retries=3,
            retryable_exceptions=(RetryableError, TimeoutError, ConnectionError),
        )
        def _call_cu():
            return client.analyze(str(p), analyzer_id="prebuilt-layout")

        analyzer_id = "prebuilt-layout"
        result = _call_cu()

        records, warnings = _parse_records(result, str(p))

        # Determine quality based on record count and warnings
        if not records:
            quality = ExtractionQuality.DEGRADED
            warnings.append("No records extracted from document")
        elif len(warnings) > 3:
            quality = ExtractionQuality.PARTIAL
        else:
            quality = ExtractionQuality.FULL

        extraction = ExtractionResult(
            method=ExtractionMethod.CONTENT_UNDERSTANDING,
            records=records,
            quality=quality,
            source_sheets=[],
            warnings=warnings,
        )
        return extraction.model_dump()

    except RuntimeError as e:
        return {"error": str(e), "details": "ContentUnderstandingError"}
    except Exception as e:
        return {"error": str(e), "details": type(e).__name__}


TOOL_SCHEMA = {
    "name": "extract_with_cu",
    "description": (
        "Extract structured data from Excel or PDF using Azure AI Foundry "
        "Content Understanding. Handles all PDF types (digital, scanned, freeform) "
        "with layout-aware extraction."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "file_path": {
                "type": "string",
                "description": "Path to the document",
            },
            "doc_type": {
                "type": "string",
                "enum": ["excel", "pdf"],
                "description": "Document type",
            },
        },
        "required": ["file_path"],
    },
}
