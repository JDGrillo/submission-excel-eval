"""Reconciliation tool for multi-source results."""

from __future__ import annotations

from typing import Any

from rapidfuzz import fuzz

from src.auditor import _identity_string

from agent.models.extraction import (
    ExtractionMethod,
    ExtractionQuality,
    ExtractionResult,
    ExtractedRecord,
    Provenance,
)

MATCH_THRESHOLD = 85.0  # token_set_ratio threshold


def _get_identity(record: dict[str, Any]) -> str:
    """Get identity string from an ExtractedRecord dict."""
    return record.get("identity_string", "") or _identity_string(
        record.get("fields", {})
    )


def _match_locations(
    cu_records: list[dict[str, Any]], det_records: list[dict[str, Any]]
) -> list[tuple[dict[str, Any] | None, dict[str, Any] | None]]:
    """Align locations across both extractions by identity matching.

    Returns list of (cu_record | None, det_record | None) pairs.
    """
    matched_pairs: list[tuple[dict[str, Any] | None, dict[str, Any] | None]] = []
    used_det: set[int] = set()

    for cu_rec in cu_records:
        cu_id = _get_identity(cu_rec)
        best_score = 0.0
        best_idx = -1

        for i, det_rec in enumerate(det_records):
            if i in used_det:
                continue
            det_id = _get_identity(det_rec)
            score = fuzz.token_set_ratio(cu_id, det_id)
            if score > best_score:
                best_score = score
                best_idx = i

        if best_score >= MATCH_THRESHOLD and best_idx >= 0:
            matched_pairs.append((cu_rec, det_records[best_idx]))
            used_det.add(best_idx)
        else:
            matched_pairs.append((cu_rec, None))

    # Unmatched det records
    for i, det_rec in enumerate(det_records):
        if i not in used_det:
            matched_pairs.append((None, det_rec))

    return matched_pairs


def _values_agree(
    a: Any,
    b: Any,
    numeric_tolerance_abs: float = 1.0,
    numeric_tolerance_rel: float = 0.01,
) -> bool:
    """Check if two values agree within tolerance."""
    if a is None or b is None:
        return False
    # Numeric comparison
    try:
        na = float(str(a).replace(",", "").replace("$", "").strip())
        nb = float(str(b).replace(",", "").replace("$", "").strip())
        diff = abs(na - nb)
        return diff <= numeric_tolerance_abs or diff <= abs(na) * numeric_tolerance_rel
    except (ValueError, TypeError):
        pass
    # String comparison
    return str(a).strip().lower() == str(b).strip().lower()


def _reconcile_fields(
    cu_fields: dict[str, Any] | None,
    det_fields: dict[str, Any] | None,
    numeric_tolerance_abs: float = 1.0,
    numeric_tolerance_rel: float = 0.01,
) -> list[dict[str, Any]]:
    """Merge fields from both extractions.

    Returns list of field dicts with:
      - field_name, merged_value, cu_value, det_value, agreement, needs_judgment
    """
    cu_fields = cu_fields or {}
    det_fields = det_fields or {}

    all_keys = set(cu_fields.keys()) | set(det_fields.keys())
    results: list[dict[str, Any]] = []

    for key in sorted(all_keys):
        cu_val = cu_fields.get(key)
        det_val = det_fields.get(key)

        agreement = _values_agree(
            cu_val, det_val, numeric_tolerance_abs, numeric_tolerance_rel
        )

        if agreement:
            merged_value = det_val  # prefer deterministic when agreed
        elif cu_val is not None and det_val is None:
            merged_value = cu_val
        elif det_val is not None and cu_val is None:
            merged_value = det_val
        else:
            # Disagreement — prefer deterministic for numeric, flag for judgment
            merged_value = det_val

        # needs_judgment only when both have values and they disagree
        needs_judgment = cu_val is not None and det_val is not None and not agreement

        results.append(
            {
                "field_name": key,
                "merged_value": merged_value,
                "cu_value": cu_val,
                "det_value": det_val,
                "agreement": agreement,
                "needs_judgment": needs_judgment,
            }
        )

    return results


def reconcile(
    cu_extraction: dict[str, Any], det_extraction: dict[str, Any]
) -> dict[str, Any]:
    """Agent function tool: reconcile dual extractions.

    Args:
        cu_extraction: ExtractionResult from CU
        det_extraction: ExtractionResult from deterministic

    Returns:
        {
            "merged_extraction": ExtractionResult (unified),
            "agreements": [{location_key, field, agreed_value}],
            "disagreements": [{location_key, field, cu_value, det_value, needs_judgment}],
            "unmatched_cu": [...],
            "unmatched_det": [...]
        }
    """
    try:
        cu_records = cu_extraction.get("records", [])
        det_records = det_extraction.get("records", [])

        pairs = _match_locations(cu_records, det_records)

        merged_records: list[dict[str, Any]] = []
        agreements: list[dict[str, Any]] = []
        disagreements: list[dict[str, Any]] = []
        unmatched_cu: list[dict[str, Any]] = []
        unmatched_det: list[dict[str, Any]] = []

        for cu_rec, det_rec in pairs:
            if cu_rec is None and det_rec is not None:
                # Only in deterministic
                unmatched_det.append(
                    {
                        "identity": _get_identity(det_rec),
                        "fields": det_rec.get("fields", {}),
                    }
                )
                merged_records.append(det_rec)
                continue

            if det_rec is None and cu_rec is not None:
                # Only in CU
                unmatched_cu.append(
                    {
                        "identity": _get_identity(cu_rec),
                        "fields": cu_rec.get("fields", {}),
                    }
                )
                merged_records.append(cu_rec)
                continue

            # Both present — reconcile fields
            cu_fields = cu_rec.get("fields", {}) if cu_rec else {}
            det_fields = det_rec.get("fields", {}) if det_rec else {}
            location_key = _get_identity(det_rec) if det_rec else _get_identity(cu_rec)

            field_results = _reconcile_fields(cu_fields, det_fields)

            merged_fields: dict[str, Any] = {}
            for fr in field_results:
                merged_fields[fr["field_name"]] = fr["merged_value"]
                if fr["agreement"]:
                    agreements.append(
                        {
                            "location_key": location_key,
                            "field": fr["field_name"],
                            "agreed_value": fr["merged_value"],
                        }
                    )
                elif fr["needs_judgment"]:
                    disagreements.append(
                        {
                            "location_key": location_key,
                            "field": fr["field_name"],
                            "cu_value": fr["cu_value"],
                            "det_value": fr["det_value"],
                            "needs_judgment": True,
                        }
                    )

            # Use det provenance as primary
            prov = (det_rec or cu_rec or {}).get("provenance", {})
            merged_records.append(
                {
                    "fields": merged_fields,
                    "provenance": prov,
                    "identity_string": location_key,
                }
            )

        # Determine quality
        total_fields = len(agreements) + len(disagreements)
        if total_fields == 0:
            quality = ExtractionQuality.DEGRADED
        elif len(disagreements) / max(total_fields, 1) > 0.2:
            quality = ExtractionQuality.PARTIAL
        else:
            quality = ExtractionQuality.FULL

        merged_extraction = ExtractionResult(
            method=ExtractionMethod.DETERMINISTIC,  # merged result treated as deterministic-primary
            records=[
                ExtractedRecord(
                    fields=r.get("fields", {}),
                    provenance=Provenance(
                        **(r.get("provenance", {}) or {"source_file": ""})
                    ),
                    identity_string=r.get("identity_string", ""),
                )
                for r in merged_records
            ],
            quality=quality,
            source_sheets=(
                cu_extraction.get("source_sheets", [])
                + det_extraction.get("source_sheets", [])
            ),
            warnings=[],
        )

        return {
            "merged_extraction": merged_extraction.model_dump(),
            "agreements": agreements,
            "disagreements": disagreements,
            "unmatched_cu": unmatched_cu,
            "unmatched_det": unmatched_det,
        }

    except Exception as e:
        return {"error": str(e), "details": type(e).__name__}


TOOL_SCHEMA = {
    "name": "reconcile",
    "description": (
        "Merge Content Understanding and deterministic extraction results. "
        "Aligns locations by identity, flags field-level agreements and disagreements."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "cu_extraction": {
                "type": "object",
                "description": "ExtractionResult from Content Understanding",
            },
            "det_extraction": {
                "type": "object",
                "description": "ExtractionResult from deterministic extractor",
            },
        },
        "required": ["cu_extraction", "det_extraction"],
    },
}
