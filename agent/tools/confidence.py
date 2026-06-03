"""Confidence scoring tool."""

from __future__ import annotations

from itertools import combinations
from typing import Any


def _values_equal(
    a: Any, b: Any, tolerance_abs: float = 1.0, tolerance_rel: float = 0.01
) -> bool:
    """Compare values with numeric tolerance."""
    if a is None or b is None:
        return False
    # Numeric comparison
    try:
        na = float(str(a).replace(",", "").replace("$", "").strip())
        nb = float(str(b).replace(",", "").replace("$", "").strip())
        diff = abs(na - nb)
        return diff <= tolerance_abs or (na != 0 and diff <= abs(na) * tolerance_rel)
    except (ValueError, TypeError):
        pass
    return str(a).strip().lower() == str(b).strip().lower()


def compute_field_confidence(
    cu_value: Any = None,
    det_value: Any = None,
    pipeline_value: Any = None,
    llm_verdict: str | None = None,
    llm_boost: float = 0.3,
) -> dict[str, Any]:
    """Compute confidence for a single field.

    Returns:
        {"score": float 0-1, "basis": str explanation}
    """
    sources = [("cu", cu_value), ("det", det_value), ("pipeline", pipeline_value)]
    non_null = [(name, v) for name, v in sources if v is not None]

    if not non_null:
        return {"score": 0.0, "basis": "no sources"}

    if len(non_null) == 1:
        base = 0.5  # single source capped
        basis = f"single source: {non_null[0][0]}"
    else:
        agreements = sum(
            1 for (_, a), (_, b) in combinations(non_null, 2) if _values_equal(a, b)
        )
        max_agreements = len(non_null) * (len(non_null) - 1) // 2
        base = agreements / max_agreements if max_agreements > 0 else 0.5
        basis = f"{agreements}/{max_agreements} agree"

    # LLM adjustment
    if llm_verdict == "confirmed":
        base = min(1.0, base + llm_boost)
        basis += " +LLM confirmed"
    elif llm_verdict == "fabricated":
        base = max(0.0, base - llm_boost)
        basis += " -LLM fabricated"

    return {"score": round(base, 3), "basis": basis}


def compute_location_confidence(field_scores: list[float]) -> float:
    """Location confidence = min of field confidences."""
    if not field_scores:
        return 0.0
    return min(field_scores)


def compute_run_confidence(location_scores: list[float]) -> float:
    """Run confidence = mean of location confidences."""
    if not location_scores:
        return 0.0
    return round(sum(location_scores) / len(location_scores), 3)


TOOL_SCHEMA = {
    "name": "compute_field_confidence",
    "description": (
        "Compute confidence score for a field based on agreement between CU extraction, "
        "deterministic extraction, and pipeline value. Optionally adjusted by LLM verdict."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "cu_value": {"description": "Value from Content Understanding extraction"},
            "det_value": {"description": "Value from deterministic extraction"},
            "pipeline_value": {"description": "Value from existing pipeline output"},
            "llm_verdict": {
                "type": "string",
                "enum": ["confirmed", "fabricated"],
                "description": "LLM judgment if available",
            },
        },
    },
}
