"""Intra-source contradiction detection — flag disagreements within source documents."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class Contradiction:
    """A detected contradiction within source documents."""

    location_key: str
    field_name: str
    values: list[dict[str, Any]]  # [{value, source_sheet, cell_ref, page_number}]
    severity: str  # "identity" or "numeric"
    description: str


IDENTITY_FIELDS = frozenset(
    {
        "insured_name",
        "name",
        "address",
        "city",
        "state",
        "zip",
        "county",
        "building_name",
        "location_name",
    }
)

NUMERIC_FIELDS = frozenset(
    {
        "building_value",
        "contents_value",
        "bi_value",
        "tiv",
        "total_insured_value",
        "deductible",
        "limit",
    }
)


def detect_contradictions(
    extraction_result: dict[str, Any],
) -> list[Contradiction]:
    """Detect contradictions within a single extraction result.

    Looks for the same identity (location) having different values for
    the same field across different sheets or pages.

    Args:
        extraction_result: Dict from extract_deterministic or extract_with_cu

    Returns:
        List of detected contradictions
    """
    records = extraction_result.get("records", [])
    if not records:
        return []

    # Group records by identity_string
    by_identity: dict[str, list[dict]] = {}
    for rec in records:
        identity = rec.get("identity_string", "")
        if identity:
            by_identity.setdefault(identity, []).append(rec)

    contradictions: list[Contradiction] = []

    for identity, recs in by_identity.items():
        if len(recs) < 2:
            continue

        # Check each field across records from different sources
        all_field_names = set()
        for rec in recs:
            all_field_names.update(rec.get("fields", {}).keys())

        for field_name in all_field_names:
            values_seen: list[dict[str, Any]] = []

            for rec in recs:
                value = rec.get("fields", {}).get(field_name)
                if value is None:
                    continue

                provenance = rec.get("provenance", {})
                values_seen.append(
                    {
                        "value": value,
                        "source_sheet": provenance.get("sheet_name", "unknown"),
                        "cell_ref": provenance.get("cell_ref"),
                        "page_number": provenance.get("page_number"),
                    }
                )

            if len(values_seen) < 2:
                continue

            # Check if values actually disagree
            unique_values = set(str(v["value"]).strip().lower() for v in values_seen)
            if len(unique_values) <= 1:
                continue

            # Determine severity
            if field_name in IDENTITY_FIELDS:
                severity = "identity"
            elif field_name in NUMERIC_FIELDS:
                severity = "numeric"
            else:
                severity = "identity"  # default

            contradictions.append(
                Contradiction(
                    location_key=identity,
                    field_name=field_name,
                    values=values_seen,
                    severity=severity,
                    description=_describe_contradiction(
                        field_name, values_seen, severity
                    ),
                )
            )

    # Check numeric sum consistency
    contradictions.extend(_check_sum_consistency(records))

    return contradictions


def _describe_contradiction(field_name: str, values: list[dict], severity: str) -> str:
    """Generate human-readable description of a contradiction."""
    val_strs = [f"'{v['value']}' (sheet: {v['source_sheet']})" for v in values]
    return f"{severity.title()} field '{field_name}' has conflicting values: {', '.join(val_strs)}"


def _check_sum_consistency(records: list[dict]) -> list[Contradiction]:
    """Check if numeric TIV equals sum of building + contents + BI."""
    contradictions: list[Contradiction] = []

    for rec in records:
        fields = rec.get("fields", {})
        identity = rec.get("identity_string", "")
        provenance = rec.get("provenance", {})

        # Try to find component values and total
        building = _to_float(fields.get("building_value"))
        contents = _to_float(fields.get("contents_value"))
        bi = _to_float(fields.get("bi_value"))
        tiv = _to_float(fields.get("tiv") or fields.get("total_insured_value"))

        if tiv is not None and any(v is not None for v in [building, contents, bi]):
            components = sum(v for v in [building, contents, bi] if v is not None)
            if components > 0 and abs(tiv - components) > 1.0:
                contradictions.append(
                    Contradiction(
                        location_key=identity,
                        field_name="tiv_sum_check",
                        values=[
                            {
                                "value": tiv,
                                "source_sheet": provenance.get("sheet_name", "unknown"),
                                "cell_ref": "TIV field",
                                "page_number": None,
                            },
                            {
                                "value": components,
                                "source_sheet": "computed",
                                "cell_ref": "sum(building+contents+bi)",
                                "page_number": None,
                            },
                        ],
                        severity="numeric",
                        description=f"TIV ({tiv}) != building ({building}) + contents ({contents}) + BI ({bi}) = {components}",
                    )
                )

    return contradictions


def _to_float(value: Any) -> float | None:
    """Safely convert a value to float."""
    if value is None:
        return None
    try:
        # Strip currency symbols and commas
        cleaned = str(value).replace(",", "").replace("$", "").strip()
        return float(cleaned)
    except (ValueError, TypeError):
        return None


def apply_contradiction_penalties(
    contradictions: list[Contradiction],
    field_confidences: dict[str, float],
    penalty: float = 0.2,
) -> dict[str, float]:
    """Lower confidence scores for fields with contradictions.

    Args:
        contradictions: Detected contradictions
        field_confidences: {field_name: confidence} mapping
        penalty: Amount to subtract from confidence

    Returns:
        Updated confidence dict with penalties applied
    """
    updated = dict(field_confidences)
    for c in contradictions:
        key = c.field_name
        if key in updated:
            updated[key] = max(0.0, updated[key] - penalty)
    return updated
