"""Extraction data models."""

from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class ExtractionMethod(str, Enum):
    CONTENT_UNDERSTANDING = "content_understanding"
    DETERMINISTIC = "deterministic"


class ExtractionQuality(str, Enum):
    FULL = "full"
    PARTIAL = "partial"
    DEGRADED = "degraded"


class Provenance(BaseModel):
    source_file: str
    sheet_name: str | None = None
    page_number: int | None = None
    cell_ref: str | None = None
    bounding_box: list[float] | None = None


class ExtractedRecord(BaseModel):
    fields: dict[str, Any]
    provenance: Provenance
    identity_string: str = ""


class ExtractionResult(BaseModel):
    method: ExtractionMethod
    records: list[ExtractedRecord]
    quality: ExtractionQuality = ExtractionQuality.FULL
    source_sheets: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
